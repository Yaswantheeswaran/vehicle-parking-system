from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from datetime import datetime
import sqlite3
import os

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'dev-key-change-in-production')

DB_PATH = 'parking.db'
TOTAL_SLOTS = 20
COUNT_PARKING_SLOTS_QUERY = 'SELECT COUNT(*) FROM parking_slots'

# ─── Database Setup ───────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.execute('''
        CREATE TABLE IF NOT EXISTS vehicles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            vehicle_number TEXT NOT NULL UNIQUE,
            vehicle_type TEXT NOT NULL,
            registered_at TEXT NOT NULL
        )
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS parking_slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slot_number INTEGER NOT NULL UNIQUE,
            is_occupied INTEGER DEFAULT 0,
            vehicle_id INTEGER,
            entry_time TEXT,
            FOREIGN KEY (vehicle_id) REFERENCES vehicles(id)
        )
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS parking_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vehicle_id INTEGER NOT NULL,
            slot_number INTEGER NOT NULL,
            entry_time TEXT NOT NULL,
            exit_time TEXT,
            fee REAL DEFAULT 0,
            FOREIGN KEY (vehicle_id) REFERENCES vehicles(id)
        )
    ''')

    # Populate slots if empty
    cur.execute('SELECT COUNT(*) FROM parking_slots')
    if cur.fetchone()[0] == 0:
        for i in range(1, TOTAL_SLOTS + 1):
            cur.execute('INSERT INTO parking_slots (slot_number) VALUES (?)', (i,))

    conn.commit()
    conn.close()

# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route('/', methods=['GET'])
def home():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT COUNT(*) FROM parking_slots WHERE is_occupied = 1')
    occupied = cur.fetchone()[0]
    cur.execute('SELECT COUNT(*) FROM vehicles')
    total_vehicles = cur.fetchone()[0]
    cur.execute(COUNT_PARKING_SLOTS_QUERY)
    total_slots = cur.fetchone()[0]
    conn.close()
    available = total_slots - occupied
    return render_template('home.html', occupied=occupied, available=available,
                           total_vehicles=total_vehicles, total_slots=total_slots)

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form['owner_name'].strip()
        phone = request.form['phone'].strip()
        vehicle_number = request.form['vehicle_number'].strip().upper()
        vehicle_type = request.form['vehicle_type']

        if not all([name, phone, vehicle_number, vehicle_type]):
            flash('All fields are required.', 'error')
            return redirect(url_for('register'))

        conn = get_db()
        cur = conn.cursor()
        try:
            cur.execute(
                'INSERT INTO vehicles (owner_name, phone, vehicle_number, vehicle_type, registered_at) VALUES (?,?,?,?,?)',
                (name, phone, vehicle_number, vehicle_type, datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            )
            conn.commit()
            flash(f'Vehicle {vehicle_number} registered successfully!', 'success')
        except sqlite3.IntegrityError:
            flash(f'Vehicle number {vehicle_number} already exists.', 'error')
        finally:
            conn.close()
        return redirect(url_for('register'))

    conn = get_db()
    vehicles = conn.execute('SELECT * FROM vehicles ORDER BY registered_at DESC').fetchall()
    conn.close()
    return render_template('register.html', vehicles=vehicles)

@app.route('/parking', methods=['GET', 'POST'])
def parking():
    conn = get_db()
    slots = conn.execute('''
        SELECT ps.*, v.vehicle_number, v.owner_name, v.vehicle_type
        FROM parking_slots ps
        LEFT JOIN vehicles v ON ps.vehicle_id = v.id
        ORDER BY ps.slot_number
    ''').fetchall()
    conn.close()
    return render_template('parking.html', slots=slots, total=TOTAL_SLOTS)

@app.route('/assign_slot', methods=['POST'])
def assign_slot():
    vehicle_number = request.form['vehicle_number'].strip().upper()
    conn = get_db()
    cur = conn.cursor()

    vehicle = cur.execute('SELECT * FROM vehicles WHERE vehicle_number = ?', (vehicle_number,)).fetchone()
    if not vehicle:
        flash(f'Vehicle {vehicle_number} not registered. Please register first.', 'error')
        conn.close()
        return redirect(url_for('parking'))

    # Check if vehicle already parked
    existing = cur.execute(
        'SELECT * FROM parking_slots WHERE vehicle_id = ? AND is_occupied = 1', (vehicle['id'],)
    ).fetchone()
    if existing:
        flash(f'Vehicle {vehicle_number} is already parked in slot {existing["slot_number"]}.', 'error')
        conn.close()
        return redirect(url_for('parking'))

    # Find free slot
    free_slot = cur.execute('SELECT * FROM parking_slots WHERE is_occupied = 0 ORDER BY slot_number LIMIT 1').fetchone()
    if not free_slot:
        flash('No parking slots available right now.', 'error')
        conn.close()
        return redirect(url_for('parking'))

    entry_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    cur.execute(
        'UPDATE parking_slots SET is_occupied=1, vehicle_id=?, entry_time=? WHERE id=?',
        (vehicle['id'], entry_time, free_slot['id'])
    )
    cur.execute(
        'INSERT INTO parking_history (vehicle_id, slot_number, entry_time) VALUES (?,?,?)',
        (vehicle['id'], free_slot['slot_number'], entry_time)
    )
    conn.commit()
    conn.close()
    flash(f'Vehicle {vehicle_number} assigned to slot {free_slot["slot_number"]}.', 'success')
    return redirect(url_for('parking'))

@app.route('/release_slot/<int:slot_id>', methods=['POST'])
def release_slot(slot_id):
    conn = get_db()
    cur = conn.cursor()

    slot = cur.execute('SELECT * FROM parking_slots WHERE id = ?', (slot_id,)).fetchone()
    if not slot or not slot['is_occupied']:
        flash('Slot not found or already empty.', 'error')
        conn.close()
        return redirect(url_for('parking'))

    exit_time = datetime.now()
    entry_dt = datetime.strptime(slot['entry_time'], '%Y-%m-%d %H:%M:%S')
    hours = max((exit_time - entry_dt).total_seconds() / 3600, 0.5)
    fee = round(hours * 20, 2)  # ₹20 per hour

    cur.execute(
        '''UPDATE parking_history SET exit_time=?, fee=?
           WHERE vehicle_id=? AND slot_number=? AND exit_time IS NULL''',
        (exit_time.strftime('%Y-%m-%d %H:%M:%S'), fee, slot['vehicle_id'], slot['slot_number'])
    )
    cur.execute(
        'UPDATE parking_slots SET is_occupied=0, vehicle_id=NULL, entry_time=NULL WHERE id=?',
        (slot_id,)
    )
    conn.commit()

    vehicle = cur.execute('SELECT vehicle_number FROM vehicles WHERE id=?', (slot['vehicle_id'],)).fetchone()
    conn.close()
    flash(f'Vehicle {vehicle["vehicle_number"]} released. Fee: ₹{fee:.2f}', 'success')
    return redirect(url_for('parking'))

@app.route('/history', methods=['GET'])
def history():
    conn = get_db()
    records = conn.execute('''
        SELECT ph.*, v.owner_name, v.vehicle_number, v.vehicle_type
        FROM parking_history ph
        JOIN vehicles v ON ph.vehicle_id = v.id
        ORDER BY ph.entry_time DESC
        LIMIT 100
    ''').fetchall()
    conn.close()
    return render_template('history.html', records=records)

@app.route('/delete_vehicle/<int:vid>', methods=['POST'])
def delete_vehicle(vid):
    conn = get_db()
    cur = conn.cursor()
    parked = cur.execute('SELECT * FROM parking_slots WHERE vehicle_id=? AND is_occupied=1', (vid,)).fetchone()
    if parked:
        flash('Cannot delete a currently parked vehicle. Release the slot first.', 'error')
    else:
        cur.execute('DELETE FROM vehicles WHERE id=?', (vid,))
        conn.commit()
        flash('Vehicle deleted successfully.', 'success')
    conn.close()
    return redirect(url_for('register'))

@app.route('/api/stats', methods=['GET'])
def api_stats():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT COUNT(*) FROM parking_slots WHERE is_occupied=1')
    occupied = cur.fetchone()[0]
    cur.execute(COUNT_PARKING_SLOTS_QUERY)
    total = cur.fetchone()[0]
    cur.execute('SELECT COALESCE(SUM(fee),0) FROM parking_history WHERE exit_time IS NOT NULL')
    revenue = cur.fetchone()[0]
    conn.close()
    return jsonify({'occupied': occupied, 'available': total - occupied, 'total': total, 'revenue': round(revenue, 2)})

if __name__ == '__main__':
    init_db()
    app.run(debug=True)