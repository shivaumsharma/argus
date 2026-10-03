"""Row builders for the tiny hand-made datasets the unit tests construct."""


def account(uid, device="", ip="10.0.0.1", signup="2026-03-01"):
    return {"user_id": uid, "signup_date": signup, "phone_number": "+919000000000",
            "email": f"{uid.lower()}@example.com", "device_fingerprint_id": device,
            "ip_address_at_signup": ip, "referral_code_used": "", "referred_by_user_id": "",
            "kyc_status": "pending", "home_pincode": "110001"}


def instrument(uid, value):
    return {"user_id": uid, "instrument_hash": value, "instrument_first_seen_date": "2026-03-01"}


def session(sid, uid, action, ts="2026-03-01 10:00:00", device="", ip="10.0.0.1"):
    return {"session_id": sid, "user_id": uid, "device_fingerprint_id": device, "ip_address": ip,
            "timestamp": ts, "action_type": action}


def order(uid, oid, value, date="2026-03-01"):
    return {"user_id": uid, "order_id": oid, "order_value": value, "order_date": date,
            "delivery_pincode": "110001"}
