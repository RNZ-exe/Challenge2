# import_sample.py
import os, json
from models import db, Equipment
from app import app
from datetime import datetime, timezone

sample_dir = os.path.join(os.path.dirname(__file__), 'sample_data')

with app.app_context():
    for fname in os.listdir(sample_dir):
        if not fname.endswith('.json'):
            continue
        fpath = os.path.join(sample_dir, fname)
        with open(fpath, 'r') as fh:
            obj = json.load(fh)
        serial = obj.get('serial')
        if not serial:
            continue
        e = Equipment.query.filter_by(serial=serial).first()
        if not e:
            e = Equipment(serial=serial)
            db.session.add(e)
        e.type = obj.get('type')
        e.model = obj.get('model')
        e.op = obj.get('op')
        e.description = obj.get('description')
        e.mobile = obj.get('mobile', False)
        e.online = obj.get('online', False)
        e.tampered = obj.get('tampered', False)
        e.battery = obj.get('battery')
        pos = obj.get('position', {})
        e.lat = pos.get('lat')
        e.lon = pos.get('lon')
        e.alt = pos.get('alt')
        e.speed = pos.get('spd')
        ts = obj.get('timestamp')
        try:
            e.last_timestamp = datetime.fromisoformat(ts.replace('Z', '+00:00')) if ts else None
        except:
            e.last_timestamp = None
        payload = obj.get('payload')
        if payload:
            e.payload = json.dumps(payload)
            if isinstance(payload, dict) and payload.get('id'):
                e.last_image_id = payload.get('id')
        e.last_seen = datetime.now(timezone.utc)
    db.session.commit()
    print("Imported sample data.")
