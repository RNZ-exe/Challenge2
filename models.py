# models.py
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

db = SQLAlchemy()

# --- Timezone Handling ---
try:
    LONDON = ZoneInfo("Europe/London")
except ZoneInfoNotFoundError:
    LONDON = timezone.utc  # fallback if tzdata not installed


class Equipment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    serial = db.Column(db.String(128), unique=True, nullable=False)
    type = db.Column(db.String(64))
    model = db.Column(db.String(64))
    op = db.Column(db.String(64))
    description = db.Column(db.String(256))
    mobile = db.Column(db.Boolean, default=False)
    online = db.Column(db.Boolean, default=False)
    tampered = db.Column(db.Boolean, default=False)
    battery = db.Column(db.Integer)
    lat = db.Column(db.Float)
    lon = db.Column(db.Float)
    alt = db.Column(db.Float)
    speed = db.Column(db.Float)
    last_timestamp = db.Column(db.DateTime)
    last_seen = db.Column(db.DateTime)
    cam_url = db.Column(db.String(256))

    # --- NEW COLUMNS ---
    last_image_id = db.Column(db.String(64), nullable=True)
    last_image_url = db.Column(db.String(256), nullable=True)

    images = db.relationship(
        'EquipmentImage',
        backref='equipment',
        lazy=True,
        cascade="all, delete-orphan"
    )


class EquipmentImage(db.Model):
    id = db.Column(db.String(64), primary_key=True)
    equipment_id = db.Column(db.Integer, db.ForeignKey('equipment.id'), nullable=False)
    timestamp = db.Column(db.DateTime, default=lambda: datetime.now(LONDON))
    payload = db.Column(db.Text)


class Alert(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    equipment_id = db.Column(db.Integer, db.ForeignKey('equipment.id'), nullable=True)
    type = db.Column(db.String(32))  # "offline", "tamper", "recovered", etc
    message = db.Column(db.String(256))
    timestamp = db.Column(db.DateTime, default=lambda: datetime.now(LONDON))

    equipment = db.relationship("Equipment", backref="alerts")
