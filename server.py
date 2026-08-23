#!/usr/bin/env python3
import json
import sqlite3
from datetime import datetime, date, time as dt_time
import time
from functools import wraps
from flask import Flask, request, jsonify, render_template_string, redirect, url_for, session

app = Flask(__name__)
app.secret_key = "change-this-to-a-random-secret-key"

# ---------------- CONFIGURATION ----------------
SRV_PORT = 5000
ADMIN_PASSWORD = "P@ssw0rd"
DB_FILE = "family_time.db"
USERS = ["mihir", "mukul"]

# Ephemeral dictionary strictly for the green online dot
ACTIVE_SESSIONS = {}

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# ---------------- DATABASE SETUP ----------------
def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS quotas (
                username TEXT PRIMARY KEY,
                seconds_left INTEGER,
                last_date TEXT
            )
        """)
        
        # Safely upgrade existing database to support dynamic daily limits
        try:
            conn.execute("ALTER TABLE quotas ADD COLUMN today_limit INTEGER")
            conn.execute("UPDATE quotas SET today_limit = seconds_left")
        except sqlite3.OperationalError:
            pass # Column already exists
            
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schedules (
                username TEXT,
                day_of_week INTEGER,
                daily_limit_seconds INTEGER,
                intervals TEXT,
                PRIMARY KEY (username, day_of_week)
            )
        """)
        conn.commit()

        for user in USERS:
            for day in range(7):
                row = conn.execute("SELECT 1 FROM schedules WHERE username = ? AND day_of_week = ?", (user, day)).fetchone()
                if not row:
                    default_secs = 9000 if day in [5, 6] else 3600
                    conn.execute("INSERT INTO schedules VALUES (?, ?, ?, ?)", (user, day, default_secs, "[]"))
        conn.commit()

init_db()

# ---------------- HELPERS ----------------
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("authenticated"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function

def get_day_schedule(conn, username, day_of_week):
    row = conn.execute("SELECT daily_limit_seconds, intervals FROM schedules WHERE username = ? AND day_of_week = ?",
                       (username, day_of_week)).fetchone()
    if row:
        return row["daily_limit_seconds"], json.loads(row["intervals"])
    return 3600, []

def is_within_allowed_intervals(intervals):
    if not intervals:
        return True
    
    now = datetime.now().time()
    for item in intervals:
        try:
            start_h, start_m = map(int, item["start"].split(":"))
            end_h, end_m = map(int, item["end"].split(":"))
            start_time = dt_time(start_h, start_m)
            end_time = dt_time(end_h, end_m)
            if start_time <= now <= end_time:
                return True
        except Exception:
            continue
    return False

def get_or_reset_user_data(conn, username):
    today = str(date.today())
    today_day_idx = date.today().weekday()
    daily_limit, _ = get_day_schedule(conn, username, today_day_idx)

    row = conn.execute("SELECT seconds_left, today_limit, last_date FROM quotas WHERE username = ?", (username,)).fetchone()
    
    if not row:
        conn.execute("INSERT INTO quotas (username, seconds_left, today_limit, last_date) VALUES (?, ?, ?, ?)", 
                     (username, daily_limit, daily_limit, today))
        conn.commit()
        return daily_limit, daily_limit
    elif row["last_date"] != today:
        conn.execute("UPDATE quotas SET seconds_left = ?, today_limit = ?, last_date = ? WHERE username = ?", 
                     (daily_limit, daily_limit, today, username))
        conn.commit()
        return daily_limit, daily_limit
        
    return row["seconds_left"], row["today_limit"]

def format_time(seconds):
    """Converts seconds into a human-readable format (e.g., 2h 30m)"""
    if seconds <= 0:
        return "0m"
    h = seconds // 3600
    m = (seconds % 3600) // 60
    if h > 0 and m > 0:
        return f"{h}h {m}m"
    elif h > 0:
        return f"{h}h"
    else:
        return f"{m}m"

# ---------------- WEB INTERFACE ----------------

LOGIN_HTML = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Login - Screen Time</title>
    <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-slate-100 min-h-screen flex items-center justify-center p-4">
    <div class="max-w-sm w-full bg-white rounded-2xl p-8 shadow-sm border border-slate-200">
        <h1 class="text-xl font-bold text-slate-800 text-center mb-1">Timekpr Server</h1>
        <p class="text-xs text-slate-500 text-center mb-6">Enter parent password to continue</p>
        {% if error %}<p class="text-xs text-rose-500 mb-4 text-center font-semibold">{{ error }}</p>{% endif %}
        <form method="POST">
            <input type="password" name="password" placeholder="Password" required autofocus class="w-full px-4 py-2.5 rounded-xl border border-slate-200 mb-4 focus:ring-2 focus:ring-blue-500 focus:outline-none text-sm">
            <button type="submit" class="w-full bg-blue-600 hover:bg-blue-700 text-white font-semibold py-2.5 rounded-xl text-sm transition">Sign In</button>
        </form>
    </div>
</body>
</html>
"""

DASHBOARD_HTML = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Dashboard - Family Time</title>
    <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-slate-100 min-h-screen p-4 sm:p-6 font-sans text-slate-800">
    <div class="max-w-md mx-auto">
        <div class="flex justify-between items-center mb-6">
            <div>
                <h1 class="text-2xl font-bold text-slate-900">Dashboard</h1>
                <p class="text-xs text-slate-500">Live Quotas & Controls (Updates every min)</p>
            </div>
            <a href="/logout" class="text-xs bg-rose-50 text-rose-600 border border-rose-200 px-3 py-1.5 rounded-lg hover:bg-rose-100">Logout</a>
        </div>
        <div class="space-y-4">
            {% for u in users %}
            <div class="bg-white rounded-2xl p-5 shadow-sm border border-slate-200">
                <div class="flex justify-between items-start mb-4">
                    <div>
                        <div class="flex items-center gap-2 mb-0.5">
                            <h2 class="text-lg font-bold capitalize text-slate-900">{{ u.name }}</h2>
                            <div class="group relative flex items-center">
                                <span class="w-2.5 h-2.5 rounded-full {% if u.is_online %}bg-emerald-500 shadow-[0_0_5px_rgba(16,185,129,0.5)]{% else %}bg-rose-500{% endif %} cursor-help"></span>
                                <div class="absolute left-1/2 -translate-x-1/2 bottom-full mb-2 hidden group-hover:block bg-slate-800 text-white text-xs px-2.5 py-1.5 rounded-md whitespace-nowrap z-10 shadow-lg">
                                    {% if u.is_online %}Online: {{ u.hostname }} ({{ u.ip }}){% else %}Offline{% endif %}
                                    <div class="absolute top-full left-1/2 -translate-x-1/2 border-4 border-transparent border-t-slate-800"></div>
                                </div>
                            </div>
                        </div>
                        <a href="/schedule/{{ u.name }}" class="text-xs text-blue-600 hover:underline font-semibold">Edit Weekly Schedule &rarr;</a>
                    </div>
                    <div class="text-right">
                        <span class="text-3xl font-mono font-bold text-slate-900">{{ u.formatted_left }}</span>
                        <div class="text-xs text-slate-400 font-mono font-medium mt-1">
                            <span>{{ u.formatted_used }}</span> / {{ u.formatted_total }} used
                        </div>
                    </div>
                </div>
                
                <div class="grid grid-cols-4 gap-2 pt-2 border-t border-slate-100">
                    <button onclick="queueAdjust('{{ u.name }}', 900)" class="bg-emerald-50 text-emerald-700 font-semibold py-2 rounded-xl text-xs hover:bg-emerald-100">+15m</button>
                    <button onclick="queueAdjust('{{ u.name }}', 1800)" class="bg-emerald-50 text-emerald-700 font-semibold py-2 rounded-xl text-xs hover:bg-emerald-100">+30m</button>
                    <button onclick="queueAdjust('{{ u.name }}', -900)" class="bg-rose-50 text-rose-700 font-semibold py-2 rounded-xl text-xs hover:bg-rose-100">-15m</button>
                    <button onclick="resetToday('{{ u.name }}')" class="bg-slate-100 text-slate-600 font-semibold py-2 rounded-xl text-xs hover:bg-slate-200">Reset</button>
                </div>
                <div id="status-{{ u.name }}" class="text-center text-[11px] text-amber-600 font-bold h-2 mt-1 opacity-0 transition-opacity"></div>
            </div>
            {% endfor %}
        </div>
    </div>
    
    <script>
        let timers = {};
        let deltas = {};
        
        let autoRefresh = setTimeout(() => location.reload(), 60000);

        function queueAdjust(user, seconds) {
            clearTimeout(autoRefresh);
            
            if (!deltas[user]) deltas[user] = 0;
            deltas[user] += seconds;

            // Calculate dynamic message based on cumulative clicks
            let total = deltas[user];
            let isAdding = total > 0;
            let absSecs = Math.abs(total);
            let h = Math.floor(absSecs / 3600);
            let m = Math.floor((absSecs % 3600) / 60);
            
            let timeStr = "";
            if (h > 0 && m > 0) timeStr = h + "hr " + m + "m";
            else if (h > 0) timeStr = h + "hr";
            else timeStr = m + "m";
            
            let msg = "No change";
            if (total !== 0) {
                msg = (isAdding ? "Adding " : "Removing ") + timeStr + "...";
            }

            let statusEl = document.getElementById(`status-${user}`);
            statusEl.innerText = msg;
            statusEl.style.opacity = 1;

            clearTimeout(timers[user]);
            timers[user] = setTimeout(async () => {
                let finalDelta = deltas[user];
                deltas[user] = 0; 
                
                if (finalDelta !== 0) {
                    await fetch('/api/adjust', {
                        method: 'POST', 
                        headers:{'Content-Type':'application/json'}, 
                        body: JSON.stringify({username: user, seconds: finalDelta})
                    });
                }
                location.reload();
            }, 3000);
        }

        async function resetToday(user) {
            if(confirm(`Reset ${user}'s time to today's scheduled limit?`)) {
                await fetch('/api/reset', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({username:user})});
                location.reload();
            }
        }
    </script>
</body>
</html>
"""

SCHEDULE_HTML = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Edit Schedule - Family Time</title>
    <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-slate-100 min-h-screen p-4 sm:p-6 font-sans text-slate-800">
    <div class="max-w-xl mx-auto">
        <div class="flex justify-between items-end mb-6">
            <div>
                <a href="/" class="text-xs text-blue-600 hover:underline font-semibold mb-1 inline-block">&larr; Back to Dashboard</a>
                <h1 class="text-2xl font-bold text-slate-900 capitalize">Edit Schedule: {{ username }}</h1>
                <p class="text-xs text-slate-500">Set daily time limits and allowed hours</p>
            </div>
        </div>
        
        <form method="POST" class="bg-white rounded-2xl p-5 shadow-sm border border-slate-200">
            <div class="space-y-5">
                {% for day in schedule %}
                <div class="border-b border-slate-100 pb-5 last:border-0 last:pb-0">
                    <h3 class="font-bold text-slate-800 mb-3">{{ day.name }}</h3>
                    <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        
                        <!-- Total Time Limit -->
                        <div>
                            <label class="block text-xs font-semibold text-slate-500 mb-1">Time Limit</label>
                            <div class="flex items-center gap-2">
                                <div class="relative w-full">
                                    <input type="number" name="h_{{ day.id }}" value="{{ day.h }}" min="0" max="23" class="w-full pl-3 pr-6 py-2 rounded-xl border border-slate-200 text-sm focus:ring-2 focus:ring-blue-500 focus:outline-none">
                                    <span class="absolute right-3 top-2 text-xs text-slate-400">h</span>
                                </div>
                                <div class="relative w-full">
                                    <input type="number" name="m_{{ day.id }}" value="{{ day.m }}" min="0" max="59" class="w-full pl-3 pr-7 py-2 rounded-xl border border-slate-200 text-sm focus:ring-2 focus:ring-blue-500 focus:outline-none">
                                    <span class="absolute right-3 top-2 text-xs text-slate-400">m</span>
                                </div>
                            </div>
                        </div>
                        
                        <!-- Allowed Intervals -->
                        <div>
                            <label class="block text-xs font-semibold text-slate-500 mb-1">Allowed Hours (e.g. 09:00-12:00)</label>
                            <input type="text" name="intervals_{{ day.id }}" value="{{ day.intervals_str }}" placeholder="Leave blank for all day" class="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm focus:ring-2 focus:ring-blue-500 focus:outline-none">
                        </div>
                        
                    </div>
                </div>
                {% endfor %}
            </div>
            
            <div class="mt-8 pt-4 border-t border-slate-100">
                <button type="submit" class="w-full bg-blue-600 hover:bg-blue-700 text-white font-bold py-3 rounded-xl text-sm transition shadow-sm">Save Schedule</button>
            </div>
        </form>
    </div>
</body>
</html>
"""

@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASSWORD:
            session["authenticated"] = True
            return redirect(url_for("dashboard"))
        else:
            error = "Invalid password. Try again."
    return render_template_string(LOGIN_HTML, error=error)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/")
@login_required
def dashboard():
    users_data = []
    now = time.time()
    
    with get_db() as conn:
        for username in USERS:
            # Fetch the dynamic data
            secs_left, today_limit = get_or_reset_user_data(conn, username)
            
            # Used time strictly bound to today's adjusted budget
            used_secs = max(0, today_limit - secs_left)
            
            # Formatted human-readable strings
            formatted_left = format_time(secs_left)
            formatted_used = format_time(used_secs)
            formatted_total = format_time(today_limit)
            
            # Online status
            session_info = ACTIVE_SESSIONS.get(username, {})
            last_seen = session_info.get("last_seen", 0)
            is_online = (now - last_seen) < 45
            
            users_data.append({
                "name": username,
                "formatted_left": formatted_left,
                "formatted_used": formatted_used,
                "formatted_total": formatted_total,
                "is_online": is_online,
                "ip": session_info.get("ip", "Unknown IP"),
                "hostname": session_info.get("hostname", "Unknown PC")
            })
            
    return render_template_string(DASHBOARD_HTML, users=users_data)


# ---------------- API ENDPOINTS ----------------
@app.route("/api/sync", methods=["POST"])
def client_sync():
    data = request.json or {}
    username = data.get("username")
    used_seconds = data.get("used_seconds", 0)

    if username:
        ACTIVE_SESSIONS[username] = {
            "last_seen": time.time(),
            "ip": request.remote_addr,
            "hostname": data.get("hostname", "Unknown PC")
        }

    with get_db() as conn:
        current_secs, _ = get_or_reset_user_data(conn, username)
        new_secs = max(0, current_secs - used_seconds)
        conn.execute("UPDATE quotas SET seconds_left = ? WHERE username = ?", (new_secs, username))
        conn.commit()

        today_idx = date.today().weekday()
        _, intervals = get_day_schedule(conn, username, today_idx)
        in_interval = is_within_allowed_intervals(intervals)
        
        effective_seconds = new_secs if in_interval else 0

    return jsonify({"username": username, "seconds_left": effective_seconds})

@app.route("/api/adjust", methods=["POST"])
@login_required
def adjust_time():
    data = request.json or {}
    username = data.get("username")
    delta = data.get("seconds", 0)
    
    with get_db() as conn:
        secs_left, today_limit = get_or_reset_user_data(conn, username)
        
        # Apply the bonus/penalty to BOTH the remaining time and the day's budget
        new_left = max(0, secs_left + delta)
        new_limit = max(0, today_limit + delta)
        
        conn.execute("UPDATE quotas SET seconds_left = ?, today_limit = ? WHERE username = ?", (new_left, new_limit, username))
        conn.commit()
        
    return jsonify({"success": True})

@app.route("/api/reset", methods=["POST"])
@login_required
def reset_time():
    data = request.json or {}
    username = data.get("username")
    today_idx = date.today().weekday()
    
    with get_db() as conn:
        daily_limit, _ = get_day_schedule(conn, username, today_idx)
        # Reset restores both fields back to the master schedule
        conn.execute("UPDATE quotas SET seconds_left = ?, today_limit = ? WHERE username = ?", (daily_limit, daily_limit, username))
        conn.commit()
        
    return jsonify({"success": True})

def main():
    app.run(host="::", port=SRV_PORT)

if __name__ == "__main__":
    main()