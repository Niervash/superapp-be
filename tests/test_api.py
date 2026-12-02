import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.core.security import hash_password
from app.main import app
from app.modules.auth.models import User


@pytest.fixture(scope="module")
def db_engine():
    settings = get_settings()
    db_url = os.environ.get("TEST_DATABASE_URL", settings.DATABASE_URL)
    engine = create_engine(db_url, pool_pre_ping=True)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db_engine):
    TestingSessionLocal = sessionmaker(bind=db_engine, autocommit=False, autoflush=False)

    # Clean all tables between tests
    with db_engine.begin() as conn:
        conn.execute(
            text("TRUNCATE TABLE student_grades, import_runs, attendances, students, classrooms, users RESTART IDENTITY CASCADE")
        )

    with TestingSessionLocal() as db:
        db.add(
            User(
                name="Admin Test",
                username="admin",
                password_hash=hash_password("admin123"),
                role="admin",
                active=True,
            )
        )
        db.add(
            User(
                name="Petugas Test",
                username="petugas",
                password_hash=hash_password("petugas123"),
                role="petugas",
                active=True,
            )
        )
        db.commit()

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    token = res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_unauthenticated_blocked(client: TestClient):
    assert client.get("/api/students").status_code == 401
    assert client.get("/api/classrooms").status_code == 401
    assert client.get("/api/reports/recap").status_code == 401


def test_rbac_petugas_cannot_import_or_manage_users(client: TestClient):
    headers = _login(client, "petugas", "petugas123")
    assert client.get("/api/auth/users", headers=headers).status_code == 403
    assert client.post("/api/classrooms", json={"name": "Test"}, headers=headers).status_code == 403


def test_import_real_ggis_xlsx_and_conflict_policies(client: TestClient):
    headers = _login(client, "admin", "admin123")
    doc_dir = Path(__file__).resolve().parents[2] / "doc"
    p1_path = doc_dir / "ABSENSI_IT_P1_SWEDEN_TA_2026-2027.xlsx"
    assert p1_path.exists()

    with p1_path.open("rb") as f:
        preview = client.post(
            "/api/imports/preview",
            files={"file": (p1_path.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            headers=headers,
        )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()
    assert pdata["template_type"] == "ggis_xlsx"
    assert pdata["detected_classroom"] == "Primary 1 Sweden"
    assert pdata["valid_count"] == 28
    assert pdata["new_count"] == 28
    assert pdata["error_count"] == 0

    with p1_path.open("rb") as f:
        commit = client.post(
            "/api/imports/commit",
            files={"file": (p1_path.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"conflict_policy": "skip"},
            headers=headers,
        )
    assert commit.status_code == 200, commit.text
    assert commit.json()["inserted_count"] == 28

    # Re-import with abort must fail with 409 and leave count at 28
    with p1_path.open("rb") as f:
        abort_res = client.post(
            "/api/imports/commit",
            files={"file": (p1_path.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"conflict_policy": "abort"},
            headers=headers,
        )
    assert abort_res.status_code == 409

    # Re-import with update must update 28
    with p1_path.open("rb") as f:
        upd_res = client.post(
            "/api/imports/commit",
            files={"file": (p1_path.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"conflict_policy": "update"},
            headers=headers,
        )
    assert upd_res.status_code == 200
    assert upd_res.json()["updated_count"] == 28


def test_attendance_and_monthly_semester_recap_csv(client: TestClient):
    admin_headers = _login(client, "admin", "admin123")
    petugas_headers = _login(client, "petugas", "petugas123")

    cls_res = client.post("/api/classrooms", json={"name": "Primary 3"}, headers=admin_headers)
    assert cls_res.status_code == 201
    cls_id = cls_res.json()["id"]

    s1 = client.post("/api/students", json={"name": "Aisyah", "classroom_id": cls_id}, headers=admin_headers).json()
    s2 = client.post("/api/students", json={"name": "Abid", "classroom_id": cls_id}, headers=admin_headers).json()

    batch = client.put(
        "/api/attendance/batch",
        json={
            "classroom_id": cls_id,
            "attendance_date": "2026-07-13",
            "records": [
                {"student_id": s1["id"], "status": "H"},
                {"student_id": s2["id"], "status": "S", "note": "Demam"},
            ],
        },
        headers=petugas_headers,
    )
    assert batch.status_code == 200, batch.text
    assert batch.json()["counts"]["H"] == 1
    assert batch.json()["counts"]["S"] == 1

    # Monthly view
    monthly = client.get(f"/api/attendance/monthly?classroom_id={cls_id}&year=2026&month=7", headers=petugas_headers)
    assert monthly.status_code == 200
    assert len(monthly.json()["dates"]) == 1

    # Semester 1 recap
    recap = client.get(
        f"/api/reports/recap?period=semester_1&year=2026&classroom_id={cls_id}",
        headers=petugas_headers,
    )
    assert recap.status_code == 200
    rdata = recap.json()
    assert rdata["totals"]["H"] == 1
    assert rdata["totals"]["S"] == 1
    assert rdata["totals"]["attendance_pct"] == 50.0

    # CSV export
    csv_res = client.get(
        f"/api/reports/export.csv?period=semester_1&year=2026&classroom_id={cls_id}",
        headers=petugas_headers,
    )
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "Aisyah" in csv_res.text


def test_grades_uh_and_accumulation(client: TestClient):
    # Unauthenticated blocked (check before logging in so TestClient has no session cookie)
    assert client.get("/api/grades/uh?uh_number=1").status_code == 401
    assert client.get("/api/grades/accumulation").status_code == 401

    admin_headers = _login(client, "admin", "admin123")
    petugas_headers = _login(client, "petugas", "petugas123")

    cls_res = client.post("/api/classrooms", json={"name": "Primary 2 Iceland"}, headers=admin_headers)
    cls_id = cls_res.json()["id"]
    s1 = client.post("/api/students", json={"name": "Aisha", "classroom_id": cls_id}, headers=admin_headers).json()
    s2 = client.post("/api/students", json={"name": "Ganendra", "classroom_id": cls_id}, headers=admin_headers).json()

    # Out-of-range score must fail validation (422)
    bad = client.put(
        "/api/grades/uh/batch",
        json={"uh_number": 1, "records": [{"student_id": s1["id"], "score": 105}]},
        headers=petugas_headers,
    )
    assert bad.status_code == 422

    # Save UH 1: s1=0 (explicit zero), s2=None (unfilled)
    res1 = client.put(
        "/api/grades/uh/batch",
        json={
            "uh_number": 1,
            "records": [
                {"student_id": s1["id"], "score": 0},
                {"student_id": s2["id"], "score": None},
            ],
        },
        headers=petugas_headers,
    )
    assert res1.status_code == 200

    # Save UH 2: s1=90
    res2 = client.put(
        "/api/grades/uh/batch",
        json={"uh_number": 2, "records": [{"student_id": s1["id"], "score": 90}]},
        headers=petugas_headers,
    )
    assert res2.status_code == 200

    # Check UH 1 view distinguishes 0 vs unfilled (None)
    uh1 = client.get(f"/api/grades/uh?uh_number=1&classroom_id={cls_id}", headers=petugas_headers).json()
    assert uh1["filled_count"] == 1
    assert uh1["unfilled_count"] == 1
    by_id = {r["student_id"]: r for r in uh1["students"]}
    assert by_id[s1["id"]]["score"] == 0
    assert by_id[s2["id"]]["score"] is None

    # Check Accumulation: s1 has (0 + 90) / 2 = 45.0; s2 has filled_count=0, average=None
    acc = client.get(f"/api/grades/accumulation?classroom_id={cls_id}", headers=petugas_headers).json()
    acc_by_id = {r["student_id"]: r for r in acc["rows"]}
    assert acc_by_id[s1["id"]]["uh1"] == 0
    assert acc_by_id[s1["id"]]["uh2"] == 90
    assert acc_by_id[s1["id"]]["uh3"] is None
    assert acc_by_id[s1["id"]]["filled_count"] == 2
    assert acc_by_id[s1["id"]]["average"] == 45.0
    assert acc_by_id[s2["id"]]["filled_count"] == 0
    assert acc_by_id[s2["id"]]["average"] is None


def test_pengguna_role_shares_students_but_isolates_grades(client: TestClient):
    admin_headers = _login(client, "admin", "admin123")

    # Admin creates shared classroom & student
    cls_res = client.post("/api/classrooms", json={"name": "Primary 4"}, headers=admin_headers)
    assert cls_res.status_code == 201
    cls_id = cls_res.json()["id"]
    student = client.post("/api/students", json={"name": "Budi", "classroom_id": cls_id}, headers=admin_headers).json()

    # Admin creates two 'pengguna' accounts
    u1_res = client.post(
        "/api/auth/users",
        json={"name": "Guru A", "username": "gurua", "password": "password123", "role": "pengguna"},
        headers=admin_headers,
    )
    u2_res = client.post(
        "/api/auth/users",
        json={"name": "Guru B", "username": "gurub", "password": "password123", "role": "pengguna"},
        headers=admin_headers,
    )
    assert u1_res.status_code == 201, u1_res.text
    assert u2_res.status_code == 201, u2_res.text

    u1_headers = _login(client, "gurua", "password123")
    u2_headers = _login(client, "gurub", "password123")

    # 'pengguna' cannot manage users or classrooms
    assert client.get("/api/auth/users", headers=u1_headers).status_code == 403
    assert client.post("/api/classrooms", json={"name": "X"}, headers=u1_headers).status_code == 403

    # Each role records a different UH 1 score for the same shared student
    assert client.put(
        "/api/grades/uh/batch",
        json={"uh_number": 1, "records": [{"student_id": student["id"], "score": 85}]},
        headers=u1_headers,
    ).status_code == 200
    assert client.put(
        "/api/grades/uh/batch",
        json={"uh_number": 1, "records": [{"student_id": student["id"], "score": 60}]},
        headers=u2_headers,
    ).status_code == 200
    assert client.put(
        "/api/grades/uh/batch",
        json={"uh_number": 1, "records": [{"student_id": student["id"], "score": 95}]},
        headers=admin_headers,
    ).status_code == 200

    # Verify strict isolation in UH view and Accumulation view
    u1_uh = client.get(f"/api/grades/uh?uh_number=1&classroom_id={cls_id}", headers=u1_headers).json()
    u2_uh = client.get(f"/api/grades/uh?uh_number=1&classroom_id={cls_id}", headers=u2_headers).json()
    adm_uh = client.get(f"/api/grades/uh?uh_number=1&classroom_id={cls_id}", headers=admin_headers).json()

    assert u1_uh["students"][0]["score"] == 85
    assert u2_uh["students"][0]["score"] == 60
    assert adm_uh["students"][0]["score"] == 95

    u1_acc = client.get(f"/api/grades/accumulation?classroom_id={cls_id}", headers=u1_headers).json()
    u2_acc = client.get(f"/api/grades/accumulation?classroom_id={cls_id}", headers=u2_headers).json()
    assert u1_acc["rows"][0]["uh1"] == 85
    assert u1_acc["rows"][0]["average"] == 85.0
    assert u2_acc["rows"][0]["uh1"] == 60
    assert u2_acc["rows"][0]["average"] == 60.0

    # Each 'pengguna' also has isolated attendance & reports for the same shared student
    assert client.put(
        "/api/attendance/batch",
        json={
            "classroom_id": cls_id,
            "attendance_date": "2026-07-13",
            "records": [{"student_id": student["id"], "status": "H"}],
        },
        headers=u1_headers,
    ).status_code == 200

    # pengguna 2 must NOT see pengguna 1's attendance in daily, monthly, or recap
    u2_daily_before = client.get(
        f"/api/attendance/daily?classroom_id={cls_id}&date=2026-07-13", headers=u2_headers
    ).json()
    assert u2_daily_before["is_saved"] is False
    assert u2_daily_before["students"][0]["status"] is None

    u2_recap_before = client.get(
        f"/api/reports/recap?period=month&year=2026&month=7&classroom_id={cls_id}", headers=u2_headers
    ).json()
    assert u2_recap_before["totals"]["total_filled"] == 0

    # pengguna 2 marks S on the same date; pengguna 1 still sees H
    assert client.put(
        "/api/attendance/batch",
        json={
            "classroom_id": cls_id,
            "attendance_date": "2026-07-13",
            "records": [{"student_id": student["id"], "status": "S"}],
        },
        headers=u2_headers,
    ).status_code == 200

    u1_daily = client.get(f"/api/attendance/daily?classroom_id={cls_id}&date=2026-07-13", headers=u1_headers).json()
    u2_daily = client.get(f"/api/attendance/daily?classroom_id={cls_id}&date=2026-07-13", headers=u2_headers).json()
    adm_daily = client.get(f"/api/attendance/daily?classroom_id={cls_id}&date=2026-07-13", headers=admin_headers).json()
    assert u1_daily["students"][0]["status"] == "H"
    assert u2_daily["students"][0]["status"] == "S"
    assert adm_daily["students"][0]["status"] is None

