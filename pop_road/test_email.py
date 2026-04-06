import os
from dotenv import load_dotenv
import smtplib

load_dotenv()

email_user = os.environ.get('EMAIL_USER')
email_pass = os.environ.get('EMAIL_PASS')

print(f"Loaded User: {email_user}")
print(f"Loaded Pass: {'***' if email_pass else 'None'}")

if not email_user or email_user == 'your_real_gmail_address@gmail.com':
    print("Default demo user found in .env. It hasn't been changed.")
else:
    try:
        print("Connecting to SMTP (smtp.gmail.com:587)...")
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(email_user, email_pass)
        print("Login successful! Disconnecting...")
        server.quit()
    except Exception as e:
        print(f"Exception during SMTP login: {e}")
