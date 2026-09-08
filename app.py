from pymongo import MongoClient
from flask import Flask, render_template, request, redirect, url_for, session
from werkzeug.utils import secure_filename 
import os
import random
import smtplib 
from email.mime.text import MIMEText
import re
import google.generativeai as genai
from werkzeug.security import generate_password_hash,check_password_hash
from dotenv import load_dotenv
from PyPDF2 import PdfReader
from docx import Document
from datetime import datetime
from bson import ObjectId
from reportlab.platypus import SimpleDocTemplate, Paragraph
from reportlab.lib.styles import getSampleStyleSheet
from flask import send_file
import io

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
app_secret=os.getenv("SECRET_KEY")
EMAIL_PASSWORD=os.getenv("EMAIL_PASSWORD")
genai.configure(api_key=GEMINI_API_KEY)
    
model=genai.GenerativeModel("gemini-3.6-flash")

app = Flask(__name__)
app.secret_key=app_secret


UPLOAD_FOLDER="static/uploads"

app.config["UPLOAD_FOLDER"]=UPLOAD_FOLDER

client = MongoClient(os.getenv("MONGODB_URI"))
db = client["chatbot_db"]
users_collections = db["users"]
chat_collection=db["chat_history"]
conversation_collection=db["conversations"]

def is_valid_password(password):
    
    if len(password) < 8:
        return False, "Password must contain at least 8 characters."

    if not re.search(r"[A-Z]", password):
        return False, "Password must contain at least one uppercase letter."

    if not re.search(r"[a-z]", password):
        return False, "Password must contain at least one lowercase letter."

    if not re.search(r"[0-9]", password):
        return False, "Password must contain at least one number."

    if not re.search(r"[!@#$%^&*(),.?\":{}|<>]", password):
        return False, "Password must contain at least one special character."

    return True, ""

@app.route('/')
def signup_page():
    return render_template("signup.html")

@app.route('/register', methods=['POST'])
def register():

    print(request.form)
    username = request.form.get('username')
    email = request.form.get('email')
    password = request.form.get('password')
    confirm_password = request.form.get('confirm_password')
    
    print("password:",(password))
    print("confirm:",(confirm_password))

    valid, message = is_valid_password(password)
    if not valid:
        return message
    
    if password != confirm_password:
        return '''
        <h2>Password does not match!</h2>
        <a href="/signup">Try Again</a>
        '''
    existing_user = users_collections.find_one({"username":username})
    if existing_user:
        return "username already exists"
    
    profile_picture = request.files["profile_picture"]
    print(request.files)
    print(profile_picture.filename)
    filename=secure_filename(profile_picture.filename)
    profile_picture.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))
    hashed_password = generate_password_hash(password)
    users_collections.insert_one({"username":username,"email":email,"password":hashed_password,"profile_picture":filename})
    
    return redirect(url_for('login_page'))


@app.route('/login', methods=(['GET','POST']))
def login_page():
   
    if request.method == 'GET':
        return render_template("login.html")

    username = request.form.get('username')
    password = request.form.get('password')

    user=users_collections.find_one({"username":username})
    if user:
       if check_password_hash(user["password"],password):
           session["username"]=user["username"]
           return redirect(url_for('home'))
       else:
           return "incorrect password"
    return "username not found"



@app.route('/home')
def home():
    if "username" not in session:
        return redirect(url_for("login_page"))
    
    return render_template("home.html",username=session["username"])
        
@app.route("/new_chat")
def new_chat():

    if "username" not in session:
        return redirect(url_for("login_page"))

    conversation = {
        "username": session["username"],
        "title": "New Chat",
        "created_at": datetime.now()
    }

    result = conversation_collection.insert_one(conversation)

    session["conversation_id"] = str(result.inserted_id)

    return redirect(url_for("chat"))

@app.route('/history')
def history():
    if "username" not in session:
        return redirect(url_for("login_page"))
    chats=list(chat_collection.find({"username":session["username"]}))
    
    return render_template("history.html",chats=chats)

@app.route('/clear_history',methods=['POST'])
def clear_history():
    if "username" not in session:
        return redirect(url_for("login_page"))
    
    chat_collection.delete_many({"username": session["username"]})
    return redirect(url_for("history"))

@app.route('/chat')
def chat():
    return render_template("chatpage.html")

@app.route('/chatbot', methods=['POST'])
def chatbot():

    user_message = request.form.get("message", "")
    uploaded_file = request.files.get("file")

    content = ""

    if uploaded_file:

        filename = uploaded_file.filename.lower()

        if filename.endswith(".pdf"):

            reader = PdfReader(uploaded_file)

            for page in reader.pages:

                text = page.extract_text()

                if text:

                    content += text + "\n"

        elif filename.endswith(".txt"):

            content = uploaded_file.read().decode("utf-8")

        elif filename.endswith(".docx"):

            doc = Document(uploaded_file)

            for p in doc.paragraphs:

                content += p.text + "\n"

        elif filename.endswith((".jpg", ".jpeg", ".png")):

            content = f"The user uploaded an image named {filename}. Please analyze or answer the user's question about it."

        elif filename.endswith((".mp3", ".wav")):

            content = "The user uploaded an audio file."

        elif filename.endswith((".mp4", ".avi", ".mov")):

            content = "The user uploaded a video file."

        else:

            content = f"The user uploaded a file named {filename}."

    prompt = f"""
Reply in the same language as the user's message.

User Message:
{user_message}

Uploaded File Content:
{content}
"""


    try:
        conversation = conversation_collection.find_one({"_id": ObjectId(session["conversation_id"])})

        if conversation["title"] == "New Chat":

            title_prompt = f"""
            Generate a short conversation title (maximum 5 words).
            Return ONLY the title.

            Message:
            {user_message}
            """

            title_response = model.generate_content(title_prompt)
            title = title_response.text.strip()

            conversation_collection.update_one({"_id": ObjectId(session["conversation_id"])},{"$set": {"title": title}}
    )

        response = model.generate_content(prompt)

        reply = response.text
        session["last_reply"] = reply
        session["last_question"] = user_message

    except Exception as e:

        reply = str(e)

    chat_collection.insert_one({
        
        "conversation_id": session["conversation_id"],

        "username": session["username"],

        "user_message": user_message,

        "bot_reply": reply,
        
        "created_at": datetime.now()

    })

    print("Message:", user_message)

    print("File:", uploaded_file.filename if uploaded_file else "No File")

    return {"reply": reply}

@app.route("/conversations")
def conversations():

    if "username" not in session:
        return redirect(url_for("login_page"))

    chats = list(
        conversation_collection.find(
            {"username": session["username"]}
        ).sort("created_at", -1)
    )

    return render_template("conversations.html",chats=chats)

@app.route("/chat/<conversation_id>")
def open_chat(conversation_id):

    if "username" not in session:
        return redirect(url_for("login_page"))

    session["conversation_id"] = conversation_id

    messages = list(chat_collection.find({
        "conversation_id": conversation_id
    }))

    return render_template("chatpage.html",messages=messages)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for("login_page"))

@app.route('/account')
def account():
    if "username" not in session:
        return redirect(url_for("login_page"))
    
    user = users_collections.find_one({"username":session["username"]})
    
    return render_template("account.html",username=user["username"],email=user["email"],profile_picture=user.get("profile_picture"))

@app.route('/update_profile_picture', methods=['POST'])
def update_profile_picture():
    if "username" not in session:
        return redirect(url_for("login_page"))

    profile_picture = request.files["profile_picture"]

    if profile_picture.filename != "":
        filename = secure_filename(profile_picture.filename)

        profile_picture.save(
            os.path.join(app.config["UPLOAD_FOLDER"], filename)
        )

        users_collections.update_one(
            {"username": session["username"]},
            {"$set": {"profile_picture": filename}}
        )

    return redirect(url_for("account"))

@app.route('/delete_account_page')
def delete_account_page():
    if "username" not in session:
        return redirect(url_for("login_page"))

    return render_template("delete_account.html")

@app.route('/delete_account', methods=['POST'])
def delete_account():

    if "username" not in session:
        return redirect(url_for("login_page"))

    password = request.form.get("password")

    user = users_collections.find_one({
        "username": session["username"]
    })

    if not check_password_hash(user["password"],password):
        return "Incorrect password."

    if user.get("profile_picture"):
        image_path = os.path.join(
            app.config["UPLOAD_FOLDER"],
            user["profile_picture"]
        )

        if os.path.exists(image_path):
            os.remove(image_path)

    chat_collection.delete_many({
        "username": session["username"]
    })

    users_collections.delete_one({
        "username": session["username"]
    })

    session.clear()

    return redirect(url_for("signup_page"))


@app.route('/change_password', methods=['GET','POST'])
def change_password():
    
    if "username" not in session:
        return redirect(url_for("login_page"))
    
    if request.method == "GET":
        return render_template("change_password.html")

    new_password = request.form.get("new_password")
    confirm_password = request.form.get("confirm_password")
    
    valid, message = is_valid_password(new_password)
    if not valid:
        return message

    user = users_collections.find_one({"username": session["username"]})

    if new_password != confirm_password:
        return "New passwords do not match."

    users_collections.update_one(
        {"username": session["username"]},
        {"$set": {"password": generate_password_hash(new_password)}}
    )

    return "Password changed successfully!"

@app.route("/forgot_password")
def forgot_password():
    return render_template("forgot_password.html")

@app.route("/send_otp", methods=["POST"])
def send_otp():

    email = request.form.get("email")

    user = users_collections.find_one({"email": email})

    if not user:
        return "Email not found."

    otp = str(random.randint(100000, 999999))

    session["otp"] = otp
    session["reset_email"] = email

    sender_email = "sainandan8055@gmail.com"
    

    msg = MIMEText(f"Your OTP for password reset is: {otp}")
    msg["Subject"] = "Password Reset OTP"
    msg["From"] = sender_email
    msg["To"] = email

    server = smtplib.SMTP("smtp.gmail.com", 587)
    server.starttls()
    server.login(sender_email, EMAIL_PASSWORD)
    server.send_message(msg)
    server.quit()

    return redirect(url_for("verify_otp"))

@app.route("/verify_otp")
def verify_otp():
    return render_template("verify_otp.html")


@app.route("/verify_otp", methods=["POST"])
def verify_otp_post():

    entered_otp = request.form.get("otp")

    if entered_otp == session.get("otp"):
        return redirect(url_for("reset_password"))

    return "Invalid OTP"

@app.route('/reset_password', methods=['GET', 'POST'])
def reset_password():

    if request.method == "GET":
        return render_template("reset_password.html")

    new_password = request.form.get("new_password")
    confirm_password = request.form.get("confirm_password")
    
    valid, message = is_valid_password(new_password)
    if not valid:
        return message
    
    if new_password != confirm_password:
            return "Passwords do not match"

    users_collections.update_one(
        {"email": session["reset_email"]},
        {"$set": {"password": generate_password_hash(new_password)}}
    )

    session.pop("otp", None)
    session.pop("reset_email", None)

    return redirect(url_for("login_page"))

@app.route("/download_pdf")
def download_pdf():

    buffer = io.BytesIO()

    doc = SimpleDocTemplate(buffer)
    styles = getSampleStyleSheet()

    story = []

    story.append(Paragraph("<b>ChatBot Assistant</b>", styles["Title"]))
    story.append(Paragraph("<br/>", styles["Normal"]))

    story.append(Paragraph("<b>Question:</b>", styles["Heading2"]))
    story.append(Paragraph(session.get("last_question", "No Question"), styles["BodyText"]))
    story.append(Paragraph("<br/>", styles["Normal"]))

    story.append(Paragraph("<b>Answer:</b>", styles["Heading2"]))
    story.append(Paragraph(session.get("last_reply", "No Answer"), styles["BodyText"]))

    doc.build(story)

    buffer.seek(0)

    return send_file(
        buffer,
        as_attachment=True,
        download_name="ChatBot_Answer.pdf",
        mimetype="application/pdf"
    )
    
@app.route("/download_word")
def download_word():

    doc = Document()

    doc.add_heading("ChatBot Assistant", level=1)

    doc.add_heading("Question", level=2)
    doc.add_paragraph(session.get("last_question", "No Question"))

    doc.add_heading("Answer", level=2)
    doc.add_paragraph(session.get("last_reply", "No Answer"))

    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)

    return send_file(
        buffer,
        as_attachment=True,
        download_name="ChatBot_Answer.docx",
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )

if __name__ == '__main__':
    app.run(host="0.0.0.0", port=5000, debug=True)
