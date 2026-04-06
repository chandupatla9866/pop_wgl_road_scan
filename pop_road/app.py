import os
import sqlite3
import random
import time
from datetime import datetime
from flask import Flask, render_template, request, jsonify, g, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = 'static/uploads'
app.config['DATABASE'] = 'database.db'
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16 MB limit
app.secret_key = 'super_secret_gwmc_key_for_demo'

# Ensure upload directory exists
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

LOCATIONS = [
    'KITS Gate 2',
    'Yerragattu Gutta Road',
    'Hanamkonda Bus Stand',
    'Ashoka Colony',
    'Hunter Road, Near Hanamkonda',
    'Mulugu Road',
    'NIT Warangal Gate'
]

MAP_COORDS = {
    'KITS Gate 2': {'top': 30, 'left': 40},
    'Yerragattu Gutta Road': {'top': 25, 'left': 45},
    'Hanamkonda Bus Stand': {'top': 75, 'left': 30},
    'Ashoka Colony': {'top': 50, 'left': 50},
    'Hunter Road, Near Hanamkonda': {'top': 80, 'left': 60},
    'Mulugu Road': {'top': 60, 'left': 25},
    'NIT Warangal Gate': {'top': 40, 'left': 70}
}

TRAFFIC_DENSITY = {
    'KITS Gate 2': 1.2, # Student zone
    'Yerragattu Gutta Road': 0.8, # Normal road
    'Hanamkonda Bus Stand': 1.6, # High traffic hub
    'Ashoka Colony': 0.5, # Low traffic residential
    'Hunter Road, Near Hanamkonda': 1.3,
    'Mulugu Road': 1.8, # NH-163 Major Highway
    'NIT Warangal Gate': 1.4 # High traffic
}

WORKERS = [
    'Ramesh K.',
    'Suresh T.',
    'Rajesh M.',
    'Unassigned'
]

def get_db():
    db = getattr(g, '_database', None)
    if db is None:
        db = g._database = sqlite3.connect(app.config['DATABASE'])
        db.row_factory = sqlite3.Row
    return db

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, '_database', None)
    if db is not None:
        db.close()

def init_db():
    with app.app_context():
        db = get_db()
        cursor = db.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT DEFAULT 'citizen',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS field_workers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                email TEXT,
                phone TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        db.commit()
        
        # Seed default field workers if none exist
        cursor.execute('SELECT COUNT(*) FROM field_workers')
        if cursor.fetchone()[0] == 0:
            default_workers = [
                ('Ramesh K.', 'ramesh', generate_password_hash('ramesh123'), 'ramesh@gwmc-fleet.in', '+91 98480 11001'),
                ('Suresh T.', 'suresh', generate_password_hash('suresh123'), 'suresh@gwmc-fleet.in', '+91 98480 11002'),
                ('Rajesh M.', 'rajesh', generate_password_hash('rajesh123'), 'rajesh@gwmc-fleet.in', '+91 98480 11003'),
            ]
            cursor.executemany(
                'INSERT INTO field_workers (name, username, password_hash, email, phone) VALUES (?, ?, ?, ?, ?)',
                default_workers
            )
            db.commit()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id TEXT UNIQUE NOT NULL,
                image_path TEXT NOT NULL,
                location TEXT NOT NULL,
                status TEXT NOT NULL,
                assigned_worker TEXT NOT NULL,
                severity TEXT NOT NULL,
                potholes_found INTEGER NOT NULL,
                confidence REAL NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        db.commit()
        
        try:
            cursor.execute('ALTER TABLE reports ADD COLUMN proof_image_path TEXT')
            db.commit()
        except sqlite3.OperationalError:
            pass
            
        try:
            cursor.execute('ALTER TABLE reports ADD COLUMN priority_score REAL DEFAULT 0.0')
            db.commit()
        except sqlite3.OperationalError:
            pass
            
        try:
            cursor.execute('ALTER TABLE reports ADD COLUMN reported_by TEXT')
            db.commit()
        except sqlite3.OperationalError:
            pass

        # Backfill old database records that have default 0.0 priority_score
        cursor.execute("SELECT ticket_id, location, confidence FROM reports WHERE priority_score=0.0 OR priority_score IS NULL")
        rows = cursor.fetchall()
        if rows:
            for r in rows:
                score = round(r['confidence'] * TRAFFIC_DENSITY.get(r['location'], 1.0), 1)
                cursor.execute("UPDATE reports SET priority_score=? WHERE ticket_id=?", (score, r['ticket_id']))
            db.commit()
        
        # Seed some data if table is empty
        cursor.execute('SELECT COUNT(*) FROM reports')
        if cursor.fetchone()[0] == 0:
            seed_data(db)

def seed_data(db):
    cursor = db.cursor()
    sample_reports = []
    for i in range(5):
        ticket_id = f"WGL-{random.randint(1000, 9999)}"
        loc = random.choice(LOCATIONS)
        status = random.choice(['Pending', 'Pending', 'Pending', 'Fixed'])
        worker = random.choice(WORKERS) if status == 'Pending' else random.choice(WORKERS[:3])
        severity = random.choice(['Low', 'Medium', 'High', 'High'])
        potholes = random.randint(1, 4)
        confidence = round(random.uniform(75.0, 98.5), 1)
        priority_score = round(confidence * TRAFFIC_DENSITY.get(loc, 1.0), 1)
        # We assume a placeholder image exists or uses static map as fallback visually in templates
        image_path = 'map.png'  
        
        sample_reports.append((ticket_id, image_path, loc, status, worker, severity, potholes, confidence, priority_score))
        
    cursor.executemany('''
        INSERT INTO reports (ticket_id, image_path, location, status, assigned_worker, severity, potholes_found, confidence, priority_score)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', sample_reports)
    db.commit()

# --- AI SIMULATION (CNN Binary Image Classification) ---
def analyze_road_damage(image_path):
    print(f"\n[CNN] Initializing Binary Image Classification for {image_path}")
    print("[CNN] Input Layer: Resizing Input to 224x224x3...")
    time.sleep(0.5)
    print("[CNN] Hidden Layer 1: Conv2D (ReLU) + Max-Pooling -> Extracting spatial edges...")
    time.sleep(0.6)
    print("[CNN] Hidden Layer 2: Conv2D (ReLU) + Max-Pooling -> Detecting texture anomalies...")
    time.sleep(0.6)
    print("[CNN] Output Layer: Dense Layer (Softmax) -> Calculating probabilities...")
    time.sleep(0.3)
    
    # Binary Classification simulation
    is_pothole = random.random() > 0.1 # 90% chance to find pothole for demo purposes
    confidence = round(random.uniform(88.0, 99.9), 1) if is_pothole else round(random.uniform(60.0, 85.0), 1)
    
    print(f"[CNN] RESULT: {'Pothole Detected' if is_pothole else 'No Pothole'} ({confidence}%)")
    
    # Map to DB legacy columns
    potholes_found = random.randint(1, 3) if is_pothole else 0
    severity = "High" if confidence > 95 else ("Medium" if confidence > 90 else "Low")
    
    return {
        "is_pothole": is_pothole,
        "potholes_found": potholes_found,
        "severity": severity,
        "confidence": confidence
    }

# --- WORKER CONTACT DIRECTORY ---
WORKER_CONTACTS = {
    'Ramesh K.':  {'email': 'ramesh@gwmc-fleet.in',  'phone': '+91 98480 11001'},
    'Suresh T.':  {'email': 'suresh@gwmc-fleet.in',  'phone': '+91 98480 11002'},
    'Rajesh M.':  {'email': 'rajesh@gwmc-fleet.in',  'phone': '+91 98480 11003'},
}

# --- EMAIL (SMTP) ---
def send_real_email(to_email, subject, body):
    sender_email = os.environ.get('EMAIL_USER', 'your_email@gmail.com')
    sender_password = os.environ.get('EMAIL_PASS', 'your_app_password')
    
    if sender_email == 'your_email@gmail.com':
        print(f"[EMAIL] Demo mode — would send to: {to_email} | Subject: {subject}")
        return False
        
    try:
        msg = MIMEMultipart()
        msg['From'] = f"WGL-RoadScan <{sender_email}>"
        msg['To'] = to_email
        msg['Subject'] = subject
        msg.attach(MIMEText(body, 'html'))
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(sender_email, sender_password)
        server.send_message(msg)
        server.quit()
        print(f"[SMTP SUCCESS] ✅ Email delivered to {to_email}")
        return True
    except Exception as e:
        print(f"[SMTP ERROR] ❌ Failed: {e}")
        return False

# --- WHATSAPP (Simulated Twilio Business API) ---
def send_whatsapp(to_phone, message):
    print(f"""\n{'='*55}
[WhatsApp Business API] 📲 OUTBOUND MESSAGE
  To      : {to_phone}
  Message : {message}
  Status  : DELIVERED ✅
{'='*55}""")
    return True

# --- DUAL-CHANNEL DISPATCHER ---
def dispatch_notifications(name, email, phone, subject, email_body, whatsapp_msg):
    print(f"\n[GWMC DISPATCH] Firing dual-channel notification to {name}...")
    send_real_email(email, subject, email_body)
    send_whatsapp(phone, whatsapp_msg)

# --- ROUTES ---

@app.route('/')
def landing():
    return render_template('landing.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        
        if username == 'admin' and password == 'wgl123':
            session['role'] = 'admin'
            return redirect(url_for('admin'))
        else:
            # Check field_workers table
            db = get_db()
            cursor = db.cursor()
            cursor.execute('SELECT * FROM field_workers WHERE username=?', (username,))
            worker_row = cursor.fetchone()
            if worker_row and check_password_hash(worker_row['password_hash'], password):
                session['role'] = 'worker'
                session['worker_name'] = worker_row['name']
                session['worker_id'] = worker_row['id']
                return redirect(url_for('worker'))
            else:
                flash('Invalid credentials. Please try again.', 'error')
            
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('landing'))

@app.route('/public-login', methods=['GET', 'POST'])
def public_login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '').strip()
        
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT * FROM users WHERE email=?", (email,))
        user = cursor.fetchone()
        
        if user and check_password_hash(user['password_hash'], password):
            session['role'] = 'citizen'
            session['citizen_email'] = email
            return redirect(url_for('index'))
        else:
            flash('Invalid email or password. Please try again or Sign Up.', 'error')
            
    return render_template('public_login.html')

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '').strip()
        
        db = get_db()
        cursor = db.cursor()
        
        cursor.execute("SELECT id FROM users WHERE email=?", (email,))
        if cursor.fetchone():
            flash('Email already registered. Please sign in.', 'error')
            return redirect(url_for('public_login'))
            
        hashed_pw = generate_password_hash(password)
        cursor.execute("INSERT INTO users (email, password_hash) VALUES (?, ?)", (email, hashed_pw))
        db.commit()
        
        send_real_email(
            email, 
            "Welcome to WGL-RoadScan", 
            f"<h3>Welcome to Warangal Smart Infrastructure</h3><p>Your account (<b>{email}</b>) has been successfully created. You can now report potholes directly to the GWMC.</p>"
        )
        
        session['role'] = 'citizen'
        session['citizen_email'] = email
        flash('Account created! A welcome email was sent to your inbox.', 'success')
        return redirect(url_for('index'))
        
    return render_template('signup.html')

@app.route('/report')
def index():
    if session.get('role') != 'citizen':
        return redirect(url_for('public_login'))
        
    citizen_email = session.get('citizen_email')
    db = get_db()
    cursor = db.cursor()
    cursor.execute('SELECT * FROM reports WHERE reported_by=? ORDER BY timestamp DESC', (citizen_email,))
    user_reports = cursor.fetchall()
    
    return render_template('index.html', user_reports=user_reports)

@app.route('/upload', methods=['POST'])
def upload_file():
    if 'file' not in request.files:
        return jsonify({"error": "No file part"}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({"error": "No selected file"}), 400
        
    if file:
        # Save file securely
        # filename = secure_filename(file.filename) - skipped for simplicity
        timestamp = int(time.time())
        filename = f"{timestamp}_{file.filename}"
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(file_path)
        
        # Run simulated AI analysis
        ai_results = analyze_road_damage(file_path)
        
        # Save to database
        db = get_db()
        cursor = db.cursor()
        ticket_id = f"WGL-{random.randint(1000, 9999)}"
        location = random.choice(LOCATIONS) # Mocking geolocation extraction
        priority_score = round(ai_results['confidence'] * TRAFFIC_DENSITY.get(location, 1.0), 1)
        
        citizen_email = session.get('citizen_email', 'Anonymous')
        cursor.execute('''
            INSERT INTO reports (ticket_id, image_path, location, status, assigned_worker, severity, potholes_found, confidence, priority_score, reported_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (ticket_id, f"uploads/{filename}", location, "Pending", "Unassigned", ai_results['severity'], ai_results['potholes_found'], ai_results['confidence'], priority_score, citizen_email))
        db.commit()
        
        return jsonify({
            "success": True,
            "ticket_id": ticket_id,
            "results": ai_results
        })

@app.route('/worker')
def worker():
    if session.get('role') != 'worker':
        return redirect(url_for('landing'))
        
    worker_name = session.get('worker_name')
    db = get_db()
    cursor = db.cursor()
    cursor.execute('SELECT * FROM reports WHERE status="Pending" AND assigned_worker=? ORDER BY priority_score DESC, timestamp DESC', (worker_name,))
    tasks = cursor.fetchall()
    return render_template('worker.html', tasks=tasks)

@app.route('/worker/fix/<ticket_id>', methods=['POST'])
def mark_fixed(ticket_id):
    if session.get('role') != 'worker':
        return redirect(url_for('landing'))
        
    proof_filename = None
    if 'proof_photo' in request.files:
        files = request.files.getlist('proof_photo')
        saved_files = []
        for i, file in enumerate(files):
            if file and file.filename != '':
                timestamp = int(time.time())
                filename = f"proof_{timestamp}_{i}_{file.filename}"
                file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                file.save(file_path)
                saved_files.append(f"uploads/{filename}")
        if saved_files:
            proof_filename = ','.join(saved_files)

    db = get_db()
    cursor = db.cursor()
    
    cursor.execute('SELECT ticket_id, location, reported_by FROM reports WHERE ticket_id=?', (ticket_id,))
    report = cursor.fetchone()
    
    cursor.execute('UPDATE reports SET status="Fixed", proof_image_path=? WHERE ticket_id=?', (proof_filename, ticket_id))
    db.commit()
    
    flash(f"Ticket {ticket_id} marked as Fixed successfully!", "success")
    
    if report and report['reported_by'] and report['reported_by'] != 'Anonymous':
        citizen_email = report['reported_by']
        dispatch_notifications(
            name='Citizen',
            email=citizen_email,
            phone='+91 99999 00000',  # Real phone would be stored at signup
            subject=f"GWMC: Your Ticket {ticket_id} is RESOLVED!",
            email_body=f"""<h3>Great News from GWMC!</h3>
                <p>The road damage you reported at <b>{report['location']}</b> has been officially fixed by the Field Crew.</p>
                <p><b>Ticket ID:</b> {ticket_id}</p>
                <p>Thank you for helping keep Warangal safe! 😊</p>""",
            whatsapp_msg=f"Hi! GWMC here. Great news - the pothole you reported at {report['location']} (Ticket: {ticket_id}) has been FIXED! Thank you for keeping Warangal safe. 😊"
        )

    return redirect(url_for('worker'))

@app.route('/admin')
def admin():
    if session.get('role') != 'admin':
        return redirect(url_for('landing'))
        
    db = get_db()
    cursor = db.cursor()
    
    # Analytics
    cursor.execute('SELECT COUNT(*) FROM reports')
    total_reports = cursor.fetchone()[0]
    
    cursor.execute('SELECT COUNT(*) FROM reports WHERE severity="High" AND status="Pending"')
    high_severity = cursor.fetchone()[0]
    
    cursor.execute('SELECT COUNT(*) FROM reports WHERE status="Pending"')
    pending_tasks = cursor.fetchone()[0]
    
    cursor.execute('SELECT COUNT(*) FROM reports WHERE status="Fixed"') # Assuming all fixed are "this month" for demo
    repaired = cursor.fetchone()[0]
    
    stats = {
        "total": total_reports,
        "high": high_severity,
        "pending": pending_tasks,
        "repaired": repaired
    }
    
    cursor.execute('SELECT * FROM reports ORDER BY status DESC, priority_score DESC, timestamp DESC')
    reports = cursor.fetchall()

    # Monsoon Risk Heatmap Logic (Locations with >1 report)
    cursor.execute('''
        SELECT location, COUNT(*) as count FROM reports 
        GROUP BY location 
    ''')
    location_data = cursor.fetchall()
    
    high_risk_locations = [row['location'] for row in location_data if row['count'] > 1]
    
    # Prepare dynamic hotspots for the Map
    hotspots = []
    for row in location_data:
        loc = row['location']
        count = row['count']
        if loc in MAP_COORDS:
            hotspots.append({
                'name': loc,
                'count': count,
                'top': MAP_COORDS[loc]['top'],
                'left': MAP_COORDS[loc]['left'],
                'is_high_risk': count > 1
            })
    
    # Pull workers list from DB
    cursor.execute('SELECT * FROM field_workers ORDER BY name')
    db_workers = cursor.fetchall()
    worker_names = ['Unassigned'] + [w['name'] for w in db_workers]
            
    return render_template('admin.html', stats=stats, reports=reports, workers=worker_names, db_workers=db_workers, high_risk_locations=high_risk_locations, hotspots=hotspots)

@app.route('/admin/assign/<ticket_id>', methods=['POST'])
def assign_worker(ticket_id):
    if session.get('role') != 'admin':
        return redirect(url_for('landing'))
    worker = request.form.get('worker')
    if worker and worker != 'Unassigned':
        db = get_db()
        cursor = db.cursor()
        cursor.execute('SELECT ticket_id, location, severity FROM reports WHERE ticket_id=?', (ticket_id,))
        report = cursor.fetchone()
        cursor.execute('UPDATE reports SET assigned_worker=? WHERE ticket_id=?', (worker, ticket_id))
        db.commit()
        
        # Look up worker contact from DB
        cursor.execute('SELECT * FROM field_workers WHERE name=?', (worker,))
        w = cursor.fetchone()
        if w and report:
            dispatch_notifications(
                name=worker,
                email=w['email'] or 'no-email@gwmc.in',
                phone=w['phone'] or '+91 00000 00000',
                subject=f"[GWMC] New Task Assigned: {ticket_id}",
                email_body=f"""<h3>New Road Repair Task Assigned</h3>
                    <p>Hello <b>{worker}</b>,</p>
                    <p>You have been assigned a new repair task:</p>
                    <ul>
                        <li><b>Ticket ID:</b> {report['ticket_id']}</li>
                        <li><b>Location:</b> {report['location']}</li>
                        <li><b>Severity:</b> {report['severity']}</li>
                    </ul>
                    <p>Please report to the location at the earliest. Stay safe!</p>""",
                whatsapp_msg=f"GWMC ALERT: New job assigned! Ticket {report['ticket_id']} at {report['location']} (Severity: {report['severity']}). Report immediately. - WGL-RoadScan"
            )
    elif worker:
        db = get_db()
        cursor = db.cursor()
        cursor.execute('UPDATE reports SET assigned_worker=? WHERE ticket_id=?', (worker, ticket_id))
        db.commit()
    return redirect(url_for('admin'))

@app.route('/admin/add-worker', methods=['POST'])
def add_worker():
    if session.get('role') != 'admin':
        return redirect(url_for('landing'))
    name     = request.form.get('name', '').strip()
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '').strip()
    email    = request.form.get('email', '').strip()
    phone    = request.form.get('phone', '').strip()
    
    if name and username and password:
        db = get_db()
        cursor = db.cursor()
        try:
            cursor.execute(
                'INSERT INTO field_workers (name, username, password_hash, email, phone) VALUES (?, ?, ?, ?, ?)',
                (name, username, generate_password_hash(password), email, phone)
            )
            db.commit()
            flash(f'Worker "{name}" added successfully! Login: {username}/{password}', 'success')
        except sqlite3.IntegrityError:
            flash(f'Username "{username}" already exists. Choose a different one.', 'error')
    return redirect(url_for('admin'))

if __name__ == '__main__':
    with app.app_context():
        init_db()
    app.run(debug=True, port=5000)
