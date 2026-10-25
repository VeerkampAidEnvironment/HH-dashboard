"""Bounded, resumable transport. Partial uploads are never field records.

Every part is committed before acknowledging it. Original submissions remain on
the tablet until assembly, digest verification, normal validation and a durable
field-event receipt have all succeeded. Live/Test use separate database handles.
"""

import base64
import binascii
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone


PART_BYTES = 256 * 1024
MAX_BYTES = 32 * 1024 * 1024


def submission_fingerprint(submission):
    mutable = {"status", "error", "syncError", "summary", "beneficiaryName"}
    stable = {key: value for key, value in submission.items() if key not in mutable}
    return hashlib.sha256(json.dumps(stable, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def receive_part(connection, payload, username, cbf):
    """Return an upload handle only after the authenticated part is durable."""
    device = payload.get("deviceId")
    sid = payload.get("submissionId")
    digest = payload.get("payloadHash")
    size, count, index = (payload.get(key) for key in ("totalBytes", "totalParts", "index"))
    if not isinstance(device, str) or not 1 <= len(device.strip()) <= 100 \
            or not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,100}", sid) \
            or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Invalid upload identity.")
    if any(not isinstance(value, int) or isinstance(value, bool) for value in (size, count, index)) \
            or not 1 <= size <= MAX_BYTES or count != (size + PART_BYTES - 1) // PART_BYTES \
            or not 0 <= index < count:
        raise ValueError("Invalid upload size or part number.")
    encoded = payload.get("data")
    if not isinstance(encoded, str) or len(encoded) > (PART_BYTES + 2) // 3 * 4:
        raise ValueError("Upload part is too large.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("Invalid upload part encoding.") from error
    if len(raw) != min(PART_BYTES, size - index * PART_BYTES):
        raise ValueError("Incomplete upload part. Retry it without changing the original visit.")
    upload_id = hashlib.sha256(json.dumps([username, cbf, device, sid, digest]).encode()).hexdigest()
    now = datetime.now(timezone.utc)
    # Only incomplete transport fragments expire. Pending tablet data and
    # completed visits are never deleted by this housekeeping operation.
    connection.execute("DELETE FROM field_uploads WHERE updated_at<?", ((now - timedelta(days=7)).isoformat(),))
    previous = connection.execute("SELECT * FROM field_uploads WHERE id=?", (upload_id,)).fetchone()
    if previous and (previous["total_bytes"] != size or previous["total_parts"] != count):
        connection.rollback()
        raise ValueError("Upload metadata changed. Keep the original visit and retry.")
    if not previous:
        usage = connection.execute("SELECT COALESCE(SUM(total_bytes),0) FROM field_uploads WHERE username=?", (username,)).fetchone()[0]
        if usage + size > 128 * 1024 * 1024:
            connection.rollback()
            raise ValueError("Too many incomplete uploads. Finish earlier uploads before starting another.")
        connection.execute("INSERT INTO field_uploads VALUES(?,?,?,?,?,?,?,?,?)",
                           (upload_id, username, cbf, device, sid, digest, size, count, now.isoformat()))
    existing = connection.execute("SELECT payload FROM field_upload_parts WHERE upload_id=? AND part_index=?", (upload_id, index)).fetchone()
    if existing and existing[0] != raw:
        connection.rollback()
        raise ValueError("This upload part conflicts with its previous copy.")
    connection.execute("INSERT OR IGNORE INTO field_upload_parts VALUES(?,?,?)", (upload_id, index, raw))
    connection.execute("UPDATE field_uploads SET updated_at=? WHERE id=?", (now.isoformat(), upload_id))
    connection.commit()
    return upload_id


def assemble_upload(connection, upload_id, username, cbf, device):
    row = connection.execute("SELECT * FROM field_uploads WHERE id=? AND username=? AND cbf_name=? AND device_id=?",
                             (upload_id, username, cbf, device)).fetchone()
    if not row:
        raise ValueError("This upload is unavailable for this account. Retry the original saved entry.")
    parts = connection.execute("SELECT part_index,payload FROM field_upload_parts WHERE upload_id=? ORDER BY part_index", (upload_id,)).fetchall()
    if len(parts) != row["total_parts"] or any(part["part_index"] != index for index, part in enumerate(parts)):
        raise ValueError("Not every upload part was received. Retry the original saved entry.")
    raw = b"".join(part["payload"] for part in parts)
    if len(raw) != row["total_bytes"] or hashlib.sha256(raw).hexdigest() != row["payload_hash"]:
        raise ValueError("Upload checksum did not match. The original tablet entry has not been confirmed.")
    try:
        submission = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError) as error:
        raise ValueError("The assembled entry is invalid.") from error
    if not isinstance(submission, dict) or submission.get("id") != row["submission_id"]:
        raise ValueError("The assembled entry has a different submission ID.")
    return submission, row["payload_hash"]
