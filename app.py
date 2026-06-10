import os, json
from datetime import datetime, date, timedelta
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, jsonify)
from werkzeug.security import check_password_hash

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def load_env():
    path = os.path.join(_BASE_DIR, "config.env")
    if not os.path.exists(path):
        path = os.path.join(os.path.dirname(_BASE_DIR), "config.env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

load_env()
import db

app = Flask(__name__)
app.secret_key = os.environ.get("DASHBOARD_SECRET", "withbangkok-secret-2026")
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)

_GUEST_ALLOWED = {"events", "my_homes", "booking_request", "logout"}

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "admin_id" not in session:
            return redirect(url_for("login"))
        if session.get("admin_role") == "guest" and request.endpoint not in _GUEST_ALLOWED:
            return redirect(url_for("events"))
        return f(*args, **kwargs)
    return decorated

# ── 인증 ────────────────────────────────────────────────────────────
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email    = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        with db.get_conn() as conn:
            row = conn.execute("SELECT * FROM admins WHERE email=?", (email,)).fetchone()
        if row and check_password_hash(row["password_hash"], password):
            session.permanent     = True
            session["admin_id"]   = row["id"]
            session["admin_name"] = row["name"]
            session["admin_role"] = row["role"] or "admin"
            return redirect(url_for("events"))
        flash("아이디 또는 비밀번호가 올바르지 않습니다.", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/ping")
def ping():
    return "ok", 200

# ── 지역 추출 헬퍼 ──────────────────────────────────────────────────
_AREA_CODE_MAP = {
    "1":"서울","2":"인천","3":"대전","4":"대구","5":"광주","6":"부산","7":"울산","8":"세종",
    "31":"경기","32":"강원","33":"충북","34":"충남","35":"전북","36":"전남","37":"경북","38":"경남","39":"제주",
}

_PROVINCE_PREFIXES = [
    ("서울","서울"),("부산","부산"),("인천","인천"),("대구","대구"),("대전","대전"),("광주","광주"),
    ("울산","울산"),("세종","세종"),("경기","경기"),("강원","강원"),
    ("충청북","충북"),("충북","충북"),("충청남","충남"),("충남","충남"),
    ("전북","전북"),("전라북","전북"),("전남","전남"),("전라남","전남"),
    ("경북","경북"),("경상북","경북"),("경남","경남"),("경상남","경남"),("제주","제주"),
]

def _region_from_addr(addr):
    if not addr:
        return ""
    for m in ["서울","부산","인천","대구","대전","광주","울산","세종"]:
        if addr.startswith(m):
            return m
    parts = addr.split()
    if len(parts) >= 2:
        city = parts[1]
        for s in ["특별자치시","광역시","특별시","시","군"]:
            city = city.replace(s, "")
        return city
    return parts[0] if parts else ""

def _province_from_addr(addr):
    if not addr:
        return ""
    for prefix, name in _PROVINCE_PREFIXES:
        if addr.startswith(prefix):
            return name
    return ""

# ── 전국 행사정보 ───────────────────────────────────────────────────
@app.route("/")
@app.route("/events")
@login_required
def events():
    import urllib.request, urllib.parse, json as _json, calendar as _cal

    TOUR_API_KEY = os.environ.get("TOUR_API_KEY", "")
    events_list, error_msg, total_count = [], None, 0

    page         = int(request.args.get("page", 1))
    area_code    = request.args.get("area_code", "").strip()
    keyword      = request.args.get("keyword", "").strip()
    _today       = date.today()
    _cur_year    = _today.year
    search_month = request.args.get("search_month", "").strip()

    if not search_month:
        start_date = f"{_cur_year}0101"
        end_date   = f"{_cur_year}1231"
    else:
        try:
            ym = search_month.replace("-", "")
            start_date = ym + "01" if len(ym) == 6 else _today.strftime("%Y%m%d")
            _sm_year, _sm_mon = int(ym[:4]), int(ym[4:6])
            _last_day = _cal.monthrange(_sm_year, _sm_mon)[1]
            end_date = f"{_sm_year}{_sm_mon:02d}{_last_day:02d}"
        except Exception:
            start_date = _today.strftime("%Y%m%d")
            end_date   = f"{_cur_year}1231"

    month_options = [("", "전체")] + [(f"{_cur_year}-{mo:02d}", f"{_cur_year}-{mo:02d}") for mo in range(1, 13)]
    num_rows = 20
    all_events = []

    if not TOUR_API_KEY:
        error_msg = "TOUR_API_KEY 환경변수가 설정되지 않았습니다."
    else:
        try:
            params = {
                "serviceKey": TOUR_API_KEY, "numOfRows": 100, "pageNo": 1,
                "MobileOS": "ETC", "MobileApp": "WithBangkok", "_type": "json",
                "arrange": "A", "eventStartDate": start_date,
            }
            url = "https://apis.data.go.kr/B551011/KorService2/searchFestival2?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = _json.loads(resp.read())

            body  = data.get("response", {}).get("body", {})
            items = body.get("items", {})
            if items:
                for item in (items.get("item") or []):
                    if isinstance(item, dict):
                        ac       = str(item.get("areacode", "")).strip()
                        location = (item.get("addr1", "") + " " + item.get("addr2", "")).strip()
                        region   = _region_from_addr(location)
                        province = _province_from_addr(location) or _AREA_CODE_MAP.get(ac, "")
                        all_events.append({
                            "title":      item.get("title", ""),
                            "start_date": item.get("eventstartdate", ""),
                            "end_date":   item.get("eventenddate", ""),
                            "location":   location,
                            "image":      item.get("firstimage", ""),
                            "tel":        item.get("tel", ""),
                            "content_id": item.get("contentid", ""),
                            "region":     region,
                            "province":   province,
                            "areacode":   ac,
                        })

            year_str = str(_cur_year)
            all_events = [e for e in all_events if not e["start_date"] or e["start_date"][:4] == year_str]

            if area_code:
                area_name = _AREA_CODE_MAP.get(area_code, "")
                if area_name:
                    all_events = [e for e in all_events if e["province"] == area_name]

            if search_month:
                ym = search_month.replace("-", "")
                all_events = [e for e in all_events if e["start_date"][:6] == ym]

            if keyword:
                kw = keyword.lower()
                all_events = [e for e in all_events if kw in e["title"].lower() or kw in e["location"].lower()]

            all_events.sort(key=lambda x: x["start_date"], reverse=True)
            total_count = len(all_events)
            start_idx   = (page - 1) * num_rows
            events_list = all_events[start_idx: start_idx + num_rows]

        except Exception as e:
            error_msg = f"API 호출 실패: {e}"

    total_pages = max(1, (total_count + num_rows - 1) // num_rows)

    area_codes = [
        ("","전체"),("1","서울"),("2","인천"),("3","대전"),("4","대구"),("5","광주"),
        ("6","부산"),("7","울산"),("8","세종"),("31","경기"),("32","강원"),("33","충북"),
        ("34","충남"),("35","전북"),("36","전남"),("37","경북"),("38","경남"),("39","제주"),
    ]

    try:
        with db.get_conn() as conn:
            registered_homes = conn.execute(
                "SELECT id,name,address,region,description,max_guests,price_per_night,contact FROM my_homes ORDER BY id"
            ).fetchall()
        homes_json = [dict(h) for h in registered_homes]
    except Exception:
        homes_json = []

    return render_template("events.html",
        events=events_list, page=page, total_pages=total_pages, total_count=total_count,
        error_msg=error_msg, area_code=area_code, search_month=search_month,
        month_options=month_options, keyword=keyword, area_codes=area_codes,
        homes_json=homes_json,
    )

# ── 내 집 등록 ──────────────────────────────────────────────────────
@app.route("/my-homes")
@login_required
def my_homes():
    import urllib.request, urllib.parse, json as _json

    with db.get_conn() as conn:
        homes = conn.execute("SELECT * FROM my_homes ORDER BY created_at DESC").fetchall()

    TOUR_API_KEY = os.environ.get("TOUR_API_KEY", "")
    all_events = []
    if TOUR_API_KEY:
        try:
            _today = date.today()
            params = {
                "serviceKey": TOUR_API_KEY, "numOfRows": 200, "pageNo": 1,
                "MobileOS": "ETC", "MobileApp": "WithBangkok", "_type": "json",
                "arrange": "A", "eventStartDate": f"{_today.year}0101",
            }
            url = "https://apis.data.go.kr/B551011/KorService2/searchFestival2?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = _json.loads(resp.read())
            for item in (data.get("response", {}).get("body", {}).get("items", {}).get("item") or []):
                if isinstance(item, dict):
                    loc = (item.get("addr1", "") + " " + item.get("addr2", "")).strip()
                    all_events.append({
                        "title":      item.get("title", ""),
                        "start_date": item.get("eventstartdate", ""),
                        "location":   loc,
                        "region":     _region_from_addr(loc),
                        "content_id": item.get("contentid", ""),
                    })
        except Exception:
            pass

    homes_with_events = []
    for h in homes:
        region = h["region"] or ""
        nearby = [e for e in all_events if region and (region in e["location"] or e["region"] == region)][:5]
        homes_with_events.append({"home": h, "nearby_events": nearby})

    is_admin = session.get("admin_role") != "guest"
    return render_template("my_homes.html", homes_with_events=homes_with_events, is_admin=is_admin)


@app.route("/my-homes/add", methods=["POST"])
@login_required
def my_homes_add():
    if session.get("admin_role") == "guest":
        return redirect(url_for("my_homes"))
    name        = request.form.get("name", "").strip()
    address     = request.form.get("address", "").strip()
    description = request.form.get("description", "").strip()
    max_guests  = int(request.form.get("max_guests", 1) or 1)
    price       = int(request.form.get("price_per_night", 0) or 0)
    contact     = request.form.get("contact", "").strip()
    email       = request.form.get("email", "").strip()
    image_url   = request.form.get("image_url", "").strip()
    region      = _region_from_addr(address)
    if not name or not address:
        flash("이름과 주소는 필수입니다.", "danger")
        return redirect(url_for("my_homes"))
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO my_homes (name,address,region,description,max_guests,price_per_night,contact,email,image_url) VALUES (?,?,?,?,?,?,?,?,?)",
            (name, address, region, description, max_guests, price, contact, email, image_url)
        )
    flash(f"'{name}' 등록 완료.", "success")
    return redirect(url_for("my_homes"))


@app.route("/my-homes/<int:home_id>/edit", methods=["POST"])
@login_required
def my_homes_edit(home_id):
    if session.get("admin_role") == "guest":
        return redirect(url_for("my_homes"))
    name        = request.form.get("name", "").strip()
    address     = request.form.get("address", "").strip()
    description = request.form.get("description", "").strip()
    max_guests  = int(request.form.get("max_guests", 1) or 1)
    price       = int(request.form.get("price_per_night", 0) or 0)
    contact     = request.form.get("contact", "").strip()
    email       = request.form.get("email", "").strip()
    image_url   = request.form.get("image_url", "").strip()
    region      = _region_from_addr(address)
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE my_homes SET name=?,address=?,region=?,description=?,max_guests=?,price_per_night=?,contact=?,email=?,image_url=? WHERE id=?",
            (name, address, region, description, max_guests, price, contact, email, image_url, home_id)
        )
    flash("수정 완료.", "success")
    return redirect(url_for("my_homes"))


@app.route("/my-homes/<int:home_id>/delete", methods=["POST"])
@login_required
def my_homes_delete(home_id):
    if session.get("admin_role") == "guest":
        return redirect(url_for("my_homes"))
    with db.get_conn() as conn:
        conn.execute("DELETE FROM my_homes WHERE id=?", (home_id,))
    flash("삭제 완료.", "success")
    return redirect(url_for("my_homes"))


@app.route("/booking/request", methods=["POST"])
def booking_request():
    data       = request.get_json() or {}
    home_id    = data.get("home_id")
    guest_name = data.get("guest_name", "").strip()
    phone      = data.get("phone", "").strip()
    num_guests = int(data.get("num_guests", 1) or 1)
    checkin    = data.get("checkin", "")
    checkout   = data.get("checkout", "")
    notes      = data.get("notes", "").strip()

    if not guest_name or not phone or not checkin or not checkout:
        return jsonify({"ok": False, "msg": "필수 항목을 모두 입력해주세요."})

    try:
        with db.get_conn() as conn:
            home = conn.execute("SELECT * FROM my_homes WHERE id=?", (home_id,)).fetchone()
    except Exception as e:
        return jsonify({"ok": False, "msg": f"숙소 조회 실패: {e}"})

    if not home:
        return jsonify({"ok": False, "msg": "숙소를 찾을 수 없습니다."})

    try:
        with db.get_conn() as conn:
            conn.execute(
                "INSERT INTO reservations (home_id,home_name,home_address,guest_name,phone,num_guests,checkin,checkout,notes) VALUES (?,?,?,?,?,?,?,?,?)",
                (home_id, home["name"], home["address"], guest_name, phone, num_guests, checkin, checkout, notes)
            )
    except Exception as e:
        return jsonify({"ok": False, "msg": f"저장 실패: {e}"})

    try:
        gmail_user = os.environ.get("GMAIL_USER", "")
        gmail_pw   = os.environ.get("GMAIL_APP_PW", "")
        if gmail_user and gmail_pw:
            import smtplib
            from email.mime.multipart import MIMEMultipart
            from email.mime.text import MIMEText
            from email.header import Header

            nights = ""
            try:
                ci = date.fromisoformat(checkin)
                co = date.fromisoformat(checkout)
                nights = f" ({(co - ci).days}박)"
            except Exception:
                pass

            html = f"""
            <div style="font-family:'Malgun Gothic',Arial,sans-serif;max-width:520px;margin:0 auto;">
              <div style="background:#1e3a5f;padding:20px 24px;border-radius:12px 12px 0 0;">
                <div style="color:#fff;font-size:16px;font-weight:700;">🏠 새 숙박 예약 요청</div>
                <div style="color:rgba(255,255,255,.6);font-size:12px;margin-top:4px;">WithBangkok</div>
              </div>
              <div style="border:1px solid #e0e4ef;border-top:none;border-radius:0 0 12px 12px;padding:24px;">
                <table style="width:100%;border-collapse:collapse;font-size:14px;">
                  <tr style="background:#f8f9fc;"><td colspan="2" style="padding:10px 12px;font-weight:700;color:#1e3a5f;">📍 숙소 정보</td></tr>
                  <tr><td style="padding:8px 12px;color:#888;width:100px;">숙소명</td><td style="padding:8px 12px;font-weight:600;">{home['name']}</td></tr>
                  <tr style="background:#fafafa;"><td style="padding:8px 12px;color:#888;">주소</td><td style="padding:8px 12px;">{home['address']}</td></tr>
                  <tr style="background:#f8f9fc;"><td colspan="2" style="padding:10px 12px;font-weight:700;color:#1e3a5f;">👤 예약자 정보</td></tr>
                  <tr><td style="padding:8px 12px;color:#888;">예약자명</td><td style="padding:8px 12px;font-weight:600;">{guest_name}</td></tr>
                  <tr style="background:#fafafa;"><td style="padding:8px 12px;color:#888;">전화번호</td><td style="padding:8px 12px;">{phone}</td></tr>
                  <tr><td style="padding:8px 12px;color:#888;">숙박인원</td><td style="padding:8px 12px;">{num_guests}명</td></tr>
                  <tr style="background:#fafafa;"><td style="padding:8px 12px;color:#888;">체크인</td><td style="padding:8px 12px;">{checkin}</td></tr>
                  <tr><td style="padding:8px 12px;color:#888;">체크아웃</td><td style="padding:8px 12px;">{checkout}{nights}</td></tr>
                  {f'<tr style="background:#fafafa;"><td style="padding:8px 12px;color:#888;">요청사항</td><td style="padding:8px 12px;">{notes}</td></tr>' if notes else ''}
                </table>
              </div>
            </div>"""

            msg = MIMEMultipart("alternative")
            msg["Subject"] = Header(f"[WithBangkok] 숙박 예약 요청 - {home['name']} ({guest_name})", "utf-8")
            msg["From"]    = f"WithBangkok <{gmail_user}>"
            msg["To"]      = gmail_user
            msg.attach(MIMEText(html, "html", "utf-8"))

            with smtplib.SMTP("smtp.gmail.com", 587) as s:
                s.ehlo(); s.starttls(); s.ehlo()
                s.login(gmail_user, gmail_pw)
                s.sendmail(gmail_user, gmail_user, msg.as_string())
    except Exception as e:
        app.logger.warning(f"예약 이메일 발송 실패: {e}")

    return jsonify({"ok": True, "msg": "예약 요청이 접수됐습니다. 곧 연락드리겠습니다."})


if __name__ == "__main__":
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    port  = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=debug)
