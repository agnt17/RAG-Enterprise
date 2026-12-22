from datetime import datetime, timedelta
from unittest.mock import patch

from database import Coupon, CouponUsage, Payment, User


def test_create_order_rejects_expired_coupon(client, registered_user, db):
    coupon = Coupon(
        id="EXPIRED50",
        discount_type="percentage",
        discount_value=50,
        applicable_plans='["basic", "pro"]',
        min_amount=0,
        max_uses=None,
        used_count=0,
        per_user_limit=1,
        valid_from=datetime.utcnow() - timedelta(days=10),
        valid_until=datetime.utcnow() - timedelta(days=1),
        is_active=True,
    )
    db.add(coupon)
    db.commit()

    with patch("main.is_razorpay_configured", return_value=True), patch(
        "main.create_order",
        return_value={"order_id": "order_test", "amount": 99900, "currency": "INR"},
    ):
        response = client.post(
            "/payment/create-order",
            json={"plan": "basic", "billing_cycle": "monthly", "coupon_code": "EXPIRED50"},
            headers=registered_user["headers"],
        )

    assert response.status_code == 400
    assert "expired" in response.json()["detail"].lower()


def test_create_order_enforces_coupon_per_user_limit(client, registered_user, db):
    coupon = Coupon(
        id="ONCEONLY",
        discount_type="flat",
        discount_value=250,
        applicable_plans='["basic", "pro"]',
        min_amount=0,
        max_uses=None,
        used_count=1,
        per_user_limit=1,
        valid_from=datetime.utcnow() - timedelta(days=1),
        valid_until=datetime.utcnow() + timedelta(days=30),
        is_active=True,
    )
    db.add(coupon)
    db.add(CouponUsage(coupon_id="ONCEONLY", user_id=registered_user["user_id"]))
    db.commit()

    with patch("main.is_razorpay_configured", return_value=True), patch(
        "main.create_order",
        return_value={"order_id": "order_test", "amount": 99900, "currency": "INR"},
    ):
        response = client.post(
            "/payment/create-order",
            json={"plan": "basic", "billing_cycle": "monthly", "coupon_code": "ONCEONLY"},
            headers=registered_user["headers"],
        )

    assert response.status_code == 400
    assert "already used" in response.json()["detail"].lower()


def test_coupon_validate_uses_prorated_subtotal_for_min_amount(client, registered_user, db):
    now = datetime.utcnow()
    user = db.query(User).filter(User.id == registered_user["user_id"]).first()
    user.plan = "basic"
    user.billing_cycle = "monthly"
    user.plan_started_at = now - timedelta(days=1)
    user.plan_expires_at = now + timedelta(days=29)

    coupon = Coupon(
        id="MIN2500",
        discount_type="percentage",
        discount_value=10,
        applicable_plans='["pro"]',
        min_amount=2500,
        max_uses=None,
        used_count=0,
        per_user_limit=1,
        valid_from=now - timedelta(days=1),
        valid_until=now + timedelta(days=30),
        is_active=True,
    )
    db.add(coupon)
    db.commit()

    response = client.post(
        "/coupon/validate",
        json={"code": "MIN2500", "plan": "pro", "billing_cycle": "monthly"},
        headers=registered_user["headers"],
    )

    assert response.status_code == 400
    assert "minimum order" in response.json()["detail"].lower()


def test_verify_payment_is_idempotent(client, registered_user, db):
    with patch("main.is_razorpay_configured", return_value=True), patch(
        "main.create_order",
        return_value={"order_id": "order_test_1", "amount": 117882, "currency": "INR"},
    ):
        order_res = client.post(
            "/payment/create-order",
            json={"plan": "basic", "billing_cycle": "monthly"},
            headers=registered_user["headers"],
        )
    assert order_res.status_code == 200

    payload = {
        "razorpay_order_id": "order_test_1",
        "razorpay_payment_id": "pay_test_1",
        "razorpay_signature": "sig_test_1",
        "plan": "basic",
        "billing_cycle": "monthly",
        "coupon_code": None,
    }

    with patch("main.is_razorpay_configured", return_value=True), patch(
        "main.verify_payment_signature", return_value=True
    ), patch("main.fetch_razorpay_payment", return_value=None):
        first = client.post("/payment/verify", json=payload, headers=registered_user["headers"])
        second = client.post("/payment/verify", json=payload, headers=registered_user["headers"])

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json().get("idempotent") is True

    count = db.query(Payment).filter(Payment.razorpay_payment_id == "pay_test_1").count()
    assert count == 1


def test_verify_payment_rejects_plan_tampering(client, registered_user, db):
    with patch("main.is_razorpay_configured", return_value=True), patch(
        "main.create_order",
        return_value={"order_id": "order_tamper_1", "amount": 117882, "currency": "INR"},
    ):
        order_res = client.post(
            "/payment/create-order",
            json={"plan": "basic", "billing_cycle": "monthly"},
            headers=registered_user["headers"],
        )
    assert order_res.status_code == 200

    with patch("main.is_razorpay_configured", return_value=True), patch(
        "main.verify_payment_signature", return_value=True
    ):
        verify_res = client.post(
            "/payment/verify",
            json={
                "razorpay_order_id": "order_tamper_1",
                "razorpay_payment_id": "pay_tamper_1",
                "razorpay_signature": "sig_tamper_1",
                "plan": "pro",
                "billing_cycle": "monthly",
                "coupon_code": None,
            },
            headers=registered_user["headers"],
        )

    assert verify_res.status_code == 400
    assert "mismatch" in verify_res.json()["detail"].lower()


def test_verify_payment_rejects_cross_user_order(client, registered_user, db):
    from auth import create_token, hash_password

    other_user = User(
        id="other-user-id",
        email="other@example.com",
        name="Other User",
        hashed_password=hash_password("OtherPass123!"),
        email_verified=True,
    )
    db.add(other_user)
    db.commit()
    other_headers = {"Authorization": f"Bearer {create_token(other_user.id, other_user.email)}"}

    with patch("main.is_razorpay_configured", return_value=True), patch(
        "main.create_order",
        return_value={"order_id": "order_cross_1", "amount": 117882, "currency": "INR"},
    ):
        order_res = client.post(
            "/payment/create-order",
            json={"plan": "basic", "billing_cycle": "monthly"},
            headers=registered_user["headers"],
        )
    assert order_res.status_code == 200

    with patch("main.is_razorpay_configured", return_value=True), patch(
        "main.verify_payment_signature", return_value=True
    ):
        verify_res = client.post(
            "/payment/verify",
            json={
                "razorpay_order_id": "order_cross_1",
                "razorpay_payment_id": "pay_cross_1",
                "razorpay_signature": "sig_cross_1",
                "plan": "basic",
                "billing_cycle": "monthly",
            },
            headers=other_headers,
        )
    assert verify_res.status_code == 403


def test_zero_paid_coupon_upgrade_grants_zero_proration_credit(client, registered_user, db):
    now = datetime.utcnow()
    user = db.query(User).filter(User.id == registered_user["user_id"]).first()
    user.plan = "basic"
    user.billing_cycle = "monthly"
    user.plan_started_at = now - timedelta(days=1)
    user.plan_expires_at = now + timedelta(days=29)
    db.add(Payment(
        id="pay-zero-1",
        user_id=user.id,
        razorpay_order_id="order_zero_1",
        razorpay_payment_id="pay_zero_id",
        plan="basic",
        billing_cycle="monthly",
        amount=0.0,
        base_amount=999.0,
        discount_amount=999.0,
        gst_amount=0.0,
        net_paid_ex_gst=0.0,
        status="success",
        completed_at=now - timedelta(days=1),
    ))
    db.commit()

    res = client.get(
        "/payment/calculate-upgrade",
        params={"plan": "pro", "billing_cycle": "monthly"},
        headers=registered_user["headers"],
    )
    assert res.status_code == 200
    assert res.json()["credit"] == 0.0
    assert res.json()["subtotal"] == 2999.0


def test_billing_history_includes_status_and_expired_plan_reverts_to_free(client, registered_user, db):
    now = datetime.utcnow()
    user = db.query(User).filter(User.id == registered_user["user_id"]).first()
    user.plan = "basic"
    user.billing_cycle = "monthly"
    user.plan_started_at = now - timedelta(days=35)
    user.plan_expires_at = now - timedelta(days=2)
    db.add(Payment(
        id="pay-hist-1",
        user_id=user.id,
        razorpay_order_id="order_hist_1",
        razorpay_payment_id="pay_hist_id",
        plan="basic",
        billing_cycle="monthly",
        amount=1178.82,
        status="success",
        completed_at=now - timedelta(days=35),
    ))
    db.commit()

    usage_res = client.get("/usage", headers=registered_user["headers"])
    assert usage_res.status_code == 200
    assert usage_res.json()["plan"] == "free"

    hist_res = client.get("/billing/history", headers=registered_user["headers"])
    assert hist_res.status_code == 200
    assert len(hist_res.json()["payments"]) == 1
    assert hist_res.json()["payments"][0]["status"] == "success"
