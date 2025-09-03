# app.py
"""
Single-file replacement that restores your previous behavior (poller, monitor, HLS, image storage)
and performs safe ALTER TABLE ADD COLUMN migrations for SQLite if columns are missing.

BACKUP equipment.db before running.
"""
import os
import threading
import time
import json
import io
import csv
import base64
import socket
import subprocess
import pathlib
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from flask import Flask, render_template, request, redirect, url_for, jsonify, flash, send_file
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import requests

# Optional .env (keeps compatibility with your prior setup)
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# ---------------- Config (keeps your original env variable names)
API_URL = os.getenv("API_URL", "https://kit-tracker.peacemosquitto.workers.dev")
API_TOKEN = os.getenv("API_TOKEN", "63T-nAch05-p3W5-lIn60t")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL_SECONDS", "10"))
HEARTBEAT_SECONDS = int(os.getenv("HEARTBEAT_SECONDS", "60"))  # consider offline if last_seen older than this
LONDON = ZoneInfo("Europe/London")
FFMPEG_CMD = os.getenv("FFMPEG_CMD", "ffmpeg")  # path to ffmpeg if using HLS route

# Flask + DB
app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv("DATABASE_URI", "sqlite:///equipment.db")
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.secret_key = os.getenv("FLASK_SECRET", "dev-secret")
db = SQLAlchemy(app)

# ---------------- Time helpers ----------------
def london_now():
    return datetime.now(tz=LONDON)

def parse_iso_timestamp(ts):
    """Parse ISO-like timestamps from API (handles trailing Z). Returns timezone-aware datetime in UTC."""
    if not ts:
        return None
    try:
        # Convert trailing Z -> +00:00 to make fromisoformat happy
        if ts.endswith("Z"):
            ts = ts.replace("Z", "+00:00")
        dt = datetime.fromisoformat(ts)
        # normalize to timezone aware (if naive treat as UTC)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        try:
            # fallback parse common format
            dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
            return dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None

# ---------------- Models (same fields as your last-working file) ----------------
class Equipment(db.Model):
    __tablename__ = "equipment"
    id = db.Column(db.Integer, primary_key=True)
    serial = db.Column(db.String(128), unique=True, nullable=False)
    type = db.Column(db.String(128), nullable=True)
    model = db.Column(db.String(128), nullable=True)
    op = db.Column(db.String(128), nullable=True)
    description = db.Column(db.String(512), nullable=True)
    mobile = db.Column(db.Boolean, default=False)
    online = db.Column(db.Boolean, default=False)
    tampered = db.Column(db.Boolean, default=False)
    battery = db.Column(db.Float, nullable=True)
    lat = db.Column(db.Float, nullable=True)
    lon = db.Column(db.Float, nullable=True)
    alt = db.Column(db.Float, nullable=True)
    speed = db.Column(db.Float, nullable=True)
    last_timestamp = db.Column(db.DateTime, nullable=True)  # from device payload
    last_seen = db.Column(db.DateTime, nullable=True)  # when we last updated from API
    last_image_id = db.Column(db.String(128), nullable=True)
    last_image_url = db.Column(db.String(256), nullable=True)
    cam_url = db.Column(db.String(512), nullable=True)
    created_at = db.Column(db.DateTime, default=london_now)

class EquipmentImage(db.Model):
    __tablename__ = "equipment_image"
    id = db.Column(db.String(128), primary_key=True)
    equipment_id = db.Column(db.Integer, db.ForeignKey("equipment.id"), nullable=True)
    payload = db.Column(db.Text, nullable=True)  # JSON string with base64 data etc
    timestamp = db.Column(db.DateTime, nullable=True)

class Alert(db.Model):
    __tablename__ = "alert"
    id = db.Column(db.Integer, primary_key=True)
    equipment_id = db.Column(db.Integer, db.ForeignKey("equipment.id"), nullable=True)
    level = db.Column(db.String(32), default="info")
    message = db.Column(db.String(512), nullable=False)
    timestamp = db.Column(db.DateTime, default=london_now)
    resolved = db.Column(db.Boolean, default=False)


# ------------------ DB migration helpers (safe ALTER ADD COLUMN) ------------------
def get_table_columns(table_name):
    """Return set of column names for a SQLite table (or empty set)."""
    try:
        res = db.session.execute(text(f"PRAGMA table_info('{table_name}');")).fetchall()
        return {r[1] for r in res}
    except Exception:
        return set()

def add_column_sqlite(table_name, column_def):
    """Attempt to add column (column_def must be a valid SQL column definition, e.g. 'name TEXT DEFAULT \"\"')."""
    try:
        db.session.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_def};"))
        db.session.commit()
        app.logger.info("Added column %s to %s", column_def, table_name)
    except Exception:
        app.logger.exception("Failed to add column %s to %s", column_def, table_name)
        try:
            db.session.rollback()
        except Exception:
            pass

def ensure_schema():
    """Create tables and add any missing columns expected by our models (safe, non-destructive)."""
    with app.app_context():
        db.create_all()
        # Expected equipment columns and sqlite column definitions
        equip_expected = {
            "serial": "serial TEXT DEFAULT '' NOT NULL",
            "type": "type TEXT",
            "model": "model TEXT",
            "op": "op TEXT",
            "description": "description TEXT",
            "mobile": "mobile INTEGER DEFAULT 0",
            "online": "online INTEGER DEFAULT 0",
            "tampered": "tampered INTEGER DEFAULT 0",
            "battery": "battery REAL",
            "lat": "lat REAL",
            "lon": "lon REAL",
            "alt": "alt REAL",
            "speed": "speed REAL",
            "last_timestamp": "last_timestamp DATETIME",
            "last_seen": "last_seen DATETIME",
            "last_image_id": "last_image_id TEXT",
            "last_image_url": "last_image_url TEXT",
            "cam_url": "cam_url TEXT",
            "created_at": "created_at DATETIME"
        }
        alert_expected = {
            "level": "level TEXT DEFAULT 'info'",
            "message": "message TEXT DEFAULT ''",
            "timestamp": "timestamp DATETIME",
            "resolved": "resolved INTEGER DEFAULT 0"
        }
        image_expected = {
            "id": "id TEXT",
            "equipment_id": "equipment_id INTEGER",
            "payload": "payload TEXT",
            "timestamp": "timestamp DATETIME"
        }

        existing_equip = get_table_columns("equipment")
        for c, defn in equip_expected.items():
            if c not in existing_equip:
                add_column_sqlite("equipment", defn)

        existing_alert = get_table_columns("alert")
        for c, defn in alert_expected.items():
            if c not in existing_alert:
                add_column_sqlite("alert", defn)

        existing_image = get_table_columns("equipment_image")
        for c, defn in image_expected.items():
            if c not in existing_image:
                add_column_sqlite("equipment_image", defn)


# ----------------- Utility & alert helpers -----------------
def add_alert(level, message, equipment=None):
    try:
        a = Alert(equipment_id=(equipment.id if equipment else None), level=level, message=message, timestamp=london_now())
        db.session.add(a)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        app.logger.exception("Failed add_alert: %s", e)

def try_socket_connect(rtsp_url, timeout=2.0):
    """Return True if TCP connect to host:port succeeds (used to quickly test RTSP camera reachability)."""
    try:
        if not rtsp_url:
            return False
        import urllib.parse
        p = urllib.parse.urlparse(rtsp_url)
        host = p.hostname
        port = p.port or 554
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.close()
        return True
    except Exception:
        return False


# ----------------- Poller (calls external API and updates DB) -----------------
def poller_loop():
    headers = {"Authorization": f"Bearer {API_TOKEN}"}
    while True:
        try:
            with app.app_context():
                try:
                    r = requests.get(API_URL, headers=headers, timeout=10)
                    r.raise_for_status()
                    data = r.json()
                except Exception as e:
                    add_alert("amber", f"Failed to reach API: {e}", equipment=None)
                    data = []

                items = data if isinstance(data, list) else [data]
                for obj in items:
                    serial = obj.get('serial')
                    if not serial:
                        continue
                    serial = serial.strip()
                    eq = Equipment.query.filter_by(serial=serial).first()
                    pos = obj.get('position', {}) or {}
                    ts = obj.get('timestamp')
                    last_ts = parse_iso_timestamp(ts)

                    prev_online = None
                    prev_tampered = None
                    if eq:
                        prev_online = bool(eq.online)
                        prev_tampered = bool(eq.tampered)

                    if eq is None:
                        eq = Equipment(serial=serial, created_at=london_now())
                        db.session.add(eq)
                        db.session.flush()  # ensure eq.id for images

                    # update fields
                    eq.type = obj.get('type')
                    eq.model = obj.get('model')
                    eq.op = obj.get('op')
                    eq.description = obj.get('description')
                    eq.mobile = bool(obj.get('mobile', False))
                    eq.online = bool(obj.get('online', False))
                    new_tampered = bool(obj.get('tampered', False))
                    if prev_tampered is not None and (not prev_tampered) and new_tampered:
                        add_alert("red", f"Tamper detected for {serial}", equipment=eq)
                    eq.tampered = new_tampered

                    eq.battery = obj.get('battery')

                    eq.lat = pos.get('lat')
                    eq.lon = pos.get('lon')
                    eq.alt = pos.get('alt')
                    eq.speed = obj.get('spd') or obj.get('speed')
                    eq.last_timestamp = last_ts or eq.last_timestamp
                    eq.last_seen = london_now()

                    # payload/image handling
                    payload = obj.get('payload')
                    if payload and isinstance(payload, dict) and payload.get('id'):
                        image_id = payload.get('id')
                        existing_image = EquipmentImage.query.filter_by(id=image_id).first()
                        if not existing_image:
                            new_image = EquipmentImage(
                                id=image_id,
                                equipment_id=eq.id,
                                payload=json.dumps(payload),
                                timestamp=last_ts or london_now()
                            )
                            db.session.add(new_image)
                        eq.last_image_id = image_id
                        eq.last_image_url = f"/image/{image_id}"

                    # online/offline transitions
                    if prev_online is not None and prev_online and not bool(eq.online):
                        add_alert("amber", f"{serial} lost connectivity (reported offline)", equipment=eq)
                    if prev_online is not None and (not prev_online) and bool(eq.online):
                        add_alert("info", f"{serial} back online", equipment=eq)

                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
        except Exception as e:
            app.logger.exception("Poller error: %s", e)
        time.sleep(POLL_INTERVAL)


# ----------------- Monitor (heartbeat / active checks) -----------------
def monitor_loop():
    while True:
        try:
            with app.app_context():
                threshold = london_now() - timedelta(seconds=HEARTBEAT_SECONDS)
                all_eq = Equipment.query.all()
                for eq in all_eq:
                    was_online = bool(eq.online)
                    last = eq.last_seen
                    if last is None or (last < threshold):
                        if was_online:
                            eq.online = False
                            add_alert("amber", f"{eq.serial} considered offline (no recent heartbeat)", equipment=eq)
                            db.session.add(eq)
                    else:
                        # if cam_url present, try connecting
                        if eq.cam_url:
                            reachable = try_socket_connect(eq.cam_url, timeout=2.0)
                            if not reachable and eq.online:
                                eq.online = False
                                add_alert("amber", f"{eq.serial} camera unreachable (active test)", equipment=eq)
                                db.session.add(eq)
                            elif reachable and not eq.online:
                                eq.online = True
                                add_alert("info", f"{eq.serial} camera reachable (active test)", equipment=eq)
                                db.session.add(eq)
                        else:
                            if not eq.online:
                                eq.online = True
                                db.session.add(eq)
                try:
                    db.session.commit()
                except Exception:
                    db.session.rollback()
        except Exception as e:
            app.logger.exception("Monitor loop error: %s", e)
        time.sleep(10)


# ----------------- HLS helper route (spawns ffmpeg to static/live/<md5>.m3u8) -----------------
@app.route('/hls_for')
def hls_for():
    url = request.args.get("url")
    if not url:
        return jsonify({"error": "missing url"}), 400
    h = base64.urlsafe_b64encode(hashlib_bytes(url))[:16].decode('ascii')
    out_dir = pathlib.Path("static/live")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{h}.m3u8"
    if not out_file.exists():
        cmd = [
            FFMPEG_CMD, "-rtsp_transport", "tcp", "-i", url,
            "-vf", "scale=640:360", "-r", "15",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
            "-c:a", "aac", "-ar", "44100",
            "-f", "hls",
            "-hls_time", "2",
            "-hls_list_size", "50",
            "-hls_flags", "delete_segments+program_date_time",
            str(out_file)
        ]
        # spawn ffmpeg detached (no blocking)
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return jsonify({"hls_url": f"/static/live/{out_file.name}"})

def hashlib_bytes(s):
    """Return md5 hex digest bytes for given string (helper for hls handles)."""
    import hashlib
    return hashlib.md5(s.encode()).hexdigest().encode()

# ----------------- Routes / APIs (kept same as your original working file) -----------------
@app.route('/')
def index():
    items = Equipment.query.order_by(Equipment.id.asc()).all()
    return render_template('index.html', items=items)

@app.route('/api/equipment')
def api_equipment():
    items = Equipment.query.order_by(Equipment.id.asc()).all()
    out = []
    for e in items:
        out.append({
            "id": e.id,
            "serial": e.serial,
            "type": e.type,
            "model": e.model,
            "op": e.op,
            "description": e.description,
            "mobile": e.mobile,
            "online": bool(e.online),
            "tampered": bool(e.tampered),
            "battery": e.battery,
            "lat": e.lat,
            "lon": e.lon,
            "alt": e.alt,
            "speed": e.speed,
            "last_timestamp": e.last_timestamp.isoformat() if e.last_timestamp else None,
            "last_seen": e.last_seen.isoformat() if e.last_seen else None,
            "last_image_id": getattr(e, "last_image_id", None),
            "last_image_url": getattr(e, "last_image_url", None),
            "cam_url": getattr(e, "cam_url", None)
        })
    return jsonify(out)

@app.route('/api/alerts')
def api_alerts():
    alerts = Alert.query.order_by(Alert.timestamp.desc()).limit(200).all()
    out = []
    for a in alerts:
        # preserve London timezone formatting (as before)
        try:
            ts = a.timestamp.astimezone(LONDON).isoformat()
        except Exception:
            ts = (a.timestamp.isoformat() if a.timestamp else None)
        out.append({
            "id": a.id,
            "equipment_id": a.equipment_id,
            "level": a.level,
            "message": a.message,
            "timestamp": ts,
            "resolved": bool(a.resolved)
        })
    return jsonify(out)

@app.route('/download/alerts.csv')
def download_alerts():
    alerts = Alert.query.order_by(Alert.timestamp.desc()).all()
    si = io.StringIO()
    cw = csv.writer(si)
    cw.writerow(["id","equipment_id","level","message","timestamp","resolved"])
    for a in alerts:
        try:
            ts = a.timestamp.astimezone(LONDON).isoformat()
        except Exception:
            ts = a.timestamp.isoformat() if a.timestamp else None
        cw.writerow([a.id, a.equipment_id, a.level, a.message, ts, a.resolved])
    mem = io.BytesIO()
    mem.write(si.getvalue().encode('utf-8'))
    mem.seek(0)
    return send_file(mem, mimetype='text/csv', download_name='alerts.csv', as_attachment=True)

@app.route('/download/equipment.csv')
def download_equipment():
    items = Equipment.query.order_by(Equipment.id.asc()).all()
    si = io.StringIO()
    cw = csv.writer(si)
    cw.writerow(["id","serial","type","model","op","description","battery","online","tampered","lat","lon","last_seen","last_timestamp","cam_url"])
    for e in items:
        try:
            last_seen = e.last_seen.astimezone(LONDON).isoformat() if e.last_seen else None
        except Exception:
            last_seen = e.last_seen.isoformat() if e.last_seen else None
        try:
            last_timestamp = e.last_timestamp.astimezone(LONDON).isoformat() if e.last_timestamp else None
        except Exception:
            last_timestamp = e.last_timestamp.isoformat() if e.last_timestamp else None
        cw.writerow([e.id, e.serial, e.type, e.model, e.op, e.description, e.battery, bool(e.online), bool(e.tampered), e.lat, e.lon, last_seen, last_timestamp, getattr(e, "cam_url", None)])
    mem = io.BytesIO()
    mem.write(si.getvalue().encode('utf-8'))
    mem.seek(0)
    return send_file(mem, mimetype='text/csv', download_name='equipment.csv', as_attachment=True)

@app.route('/create', methods=['GET', 'POST'])
def create():
    if request.method == 'POST':
        data = request.form.to_dict()
        serial = (data.get('serial') or '').strip()
        if not serial:
            flash("Serial is required", "danger")
            return redirect(url_for('create'))

        existing = Equipment.query.filter_by(serial=serial).first()
        if existing:
            existing.type = data.get('type')
            existing.model = data.get('model')
            existing.op = data.get('op')
            existing.description = data.get('description')
            existing.mobile = (data.get('mobile')=='on')
            existing.online = (data.get('online')=='on')
            existing.tampered = (data.get('tampered')=='on')
            existing.cam_url = data.get('cam_url') or existing.cam_url
            existing.last_seen = london_now()
            try:
                db.session.commit()
                flash("Existing device updated.", "info")
            except Exception as e:
                db.session.rollback()
                flash("Error updating existing device: " + str(e), "danger")
            return redirect(url_for('index'))

        e = Equipment(
            serial=serial,
            type=data.get('type'),
            model=data.get('model'),
            op=data.get('op'),
            description=data.get('description'),
            mobile=(data.get('mobile')=='on'),
            online=(data.get('online')=='on'),
            tampered=(data.get('tampered')=='on'),
            cam_url=data.get('cam_url'),
            last_seen=london_now()
        )
        db.session.add(e)
        try:
            db.session.commit()
            flash("Created new device.", "success")
            return redirect(url_for('index'))
        except IntegrityError:
            db.session.rollback()
            flash("Database integrity error", "danger")
            return redirect(url_for('index'))
    return render_template('form.html', item=None)

@app.route('/edit/<int:item_id>', methods=['GET', 'POST'])
def edit(item_id):
    item = Equipment.query.get_or_404(item_id)
    if request.method == 'POST':
        form = request.form
        item.type = form.get('type')
        item.model = form.get('model')
        item.op = form.get('op')
        item.description = form.get('description')
        item.mobile = (form.get('mobile')=='on')
        item.online = (form.get('online')=='on')
        item.tampered = (form.get('tampered')=='on')
        item.cam_url = form.get('cam_url') or item.cam_url
        try:
            db.session.commit()
            flash("Saved", "success")
        except Exception as e:
            db.session.rollback()
            flash("Error saving: " + str(e), "danger")
        return redirect(url_for('index'))
    return render_template('form.html', item=item)

@app.route('/delete/<int:item_id>', methods=['POST'])
def delete(item_id):
    item = Equipment.query.get_or_404(item_id)
    db.session.delete(item)
    db.session.commit()
    flash("Deleted", "success")
    return redirect(url_for('index'))

@app.route('/detail/<int:item_id>')
def detail(item_id):
    item = Equipment.query.get_or_404(item_id)
    latest_image = None
    try:
        latest_image = EquipmentImage.query.filter_by(equipment_id=item.id).order_by(EquipmentImage.timestamp.desc()).first()
    except Exception:
        latest_image = None
    return render_template('detail.html', item=item, latest_image=latest_image)

@app.route('/image/<image_id>')
def image(image_id):
    img = EquipmentImage.query.filter_by(id=image_id).first()
    if not img or not img.payload:
        return "Image not found", 404
    try:
        payload = json.loads(img.payload)
        if payload.get('id') and payload.get('id') != image_id:
            return "Image not found", 404
        if payload.get('data'):
            image_bytes = base64.b64decode(payload['data'])
            return send_file(io.BytesIO(image_bytes), mimetype=f"image/{payload.get('format','png')}")
        else:
            return "Image data not available", 404
    except Exception as e:
        return f"Error reading image: {e}", 500

# ----------------- Startup -----------------
if __name__ == '__main__':
    # ensure DB & schema and then start poller + monitor threads
    ensure_schema()

    poller = threading.Thread(target=poller_loop, daemon=True)
    poller.start()

    monitor = threading.Thread(target=monitor_loop, daemon=True)
    monitor.start()

    try:
        print("Using DB:", pathlib.Path(os.getenv("DATABASE_URI", "sqlite:///equipment.db").replace("sqlite:///", "")).resolve())
    except Exception:
        pass

    # start Flask app
    app.run(host='0.0.0.0', port=int(os.getenv("PORT", 5000)), debug=True)
