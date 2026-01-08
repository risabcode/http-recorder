from flask import Flask, render_template, request, redirect, url_for, flash
import requests
import mysql.connector
import time
import json
from config import DB_CONFIG

app = Flask(__name__)
app.secret_key = "replace-with-a-random-secret"  # for flash messages

def get_db():
    return mysql.connector.connect(**DB_CONFIG)

@app.route("/", methods=["GET", "POST"])
def index():
    result = None

    if request.method == "POST":
        target = request.form.get("target", "").strip()
        port_raw = request.form.get("port", "").strip()
        method = request.form.get("method", "GET").upper()
        headers_raw = request.form.get("headers", "")
        body = request.form.get("body", "")

        # Normalize port
        try:
            port = int(port_raw) if port_raw else (443 if target.startswith("https://") else 80)
        except ValueError:
            flash("Port must be a number", "error")
            return redirect(url_for("index"))

        # Build protocol/url
        # If user provided full URL in target, use it (ignore port then)
        if target.startswith("http://") or target.startswith("https://"):
            url = target if (":" in target) else target  # keep full
        else:
            protocol = "https" if port == 443 else "http"
            url = f"{protocol}://{target}:{port}"

        # Parse headers input (key: value per line)
        headers = {}
        if headers_raw.strip():
            for line in headers_raw.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip()] = v.strip()

        # Perform the request, but handle exceptions
        start = time.time()
        try:
            resp = requests.request(
                method=method,
                url=url,
                headers=headers if headers else None,
                data=body if body else None,
                verify=False,
                timeout=15
            )
            end = time.time()

            response_time = int((end - start) * 1000)
            response_status = resp.status_code
            response_headers = dict(resp.headers)
            response_body = resp.text

        except requests.exceptions.RequestException as e:
            # Capture error message instead of crashing
            end = time.time()
            response_time = int((end - start) * 1000)
            response_status = 0
            response_headers = {}
            response_body = f"Request failed: {type(e).__name__}: {str(e)}"

        # Store in DB
        db = get_db()
        cursor = db.cursor()
        try:
            cursor.execute("""
                INSERT INTO request_logs (
                    target_ip, port, method, url,
                    request_headers, request_body,
                    response_status, response_headers,
                    response_body, response_time_ms
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (
                target,
                port,
                method,
                url,
                json.dumps(headers, ensure_ascii=False),
                body,
                response_status,
                json.dumps(response_headers, ensure_ascii=False),
                response_body,
                response_time
            ))
            db.commit()
            inserted_id = cursor.lastrowid
        except Exception as e:
            db.rollback()
            flash(f"Database error: {e}", "error")
            inserted_id = None
        finally:
            cursor.close()
            db.close()

        # Prepare result for UI
        result = {
            "status": response_status,
            "headers": response_headers,
            "body": response_body,
            "time_ms": response_time,
            "log_id": inserted_id
        }

    return render_template("index.html", result=result)


@app.route("/dashboard")
def dashboard():
    # Pagination params
    try:
        page = int(request.args.get("page", 1))
        per_page = int(request.args.get("per_page", 20))
    except ValueError:
        page = 1
        per_page = 20

    offset = (page - 1) * per_page

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT COUNT(*) AS cnt FROM request_logs")
        total = cursor.fetchone()["cnt"]

        cursor.execute("""
            SELECT id, target_ip, port, method, response_status, response_time_ms, created_at,
                   LEFT(request_body, 200) AS request_preview,
                   LEFT(response_body, 200) AS response_preview
            FROM request_logs
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s
        """, (per_page, offset))

        rows = cursor.fetchall()
    finally:
        cursor.close()
        db.close()

    total_pages = (total + per_page - 1) // per_page if per_page else 1

    return render_template("dashboard.html",
                           rows=rows,
                           page=page,
                           per_page=per_page,
                           total=total,
                           total_pages=total_pages)


@app.route("/log/<int:log_id>")
def log_detail(log_id):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT * FROM request_logs WHERE id = %s", (log_id,))
        row = cursor.fetchone()
        if not row:
            flash("Log not found", "error")
            return redirect(url_for("dashboard"))
    finally:
        cursor.close()
        db.close()

    # Parse headers JSON for pretty display
    try:
        request_headers = json.loads(row["request_headers"]) if row.get("request_headers") else {}
    except Exception:
        request_headers = row.get("request_headers")

    try:
        response_headers = json.loads(row["response_headers"]) if row.get("response_headers") else {}
    except Exception:
        response_headers = row.get("response_headers")

    return render_template("log_detail.html", row=row,
                           request_headers=request_headers,
                           response_headers=response_headers)


if __name__ == "__main__":
    # debug True for development only
    app.run(debug=True)
