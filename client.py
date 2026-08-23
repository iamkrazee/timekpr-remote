#!/usr/bin/env python3
import subprocess
import time
import urllib.request
import urllib.error  # <-- THE CRITICAL MISSING IMPORT
import json
import re
import socket
import logging

# Configure logging
LOG_FILE = "/var/log/timekpr-sync.log"
logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

SERVER_URL = "https://tk.aloks.site/api/sync"
USERS = ["mihir", "mukul"]
POLL_INTERVAL = 15

last_local_balances = {u: None for u in USERS}

def is_user_logged_in(user):
    try:
        output = subprocess.check_output(["/usr/bin/loginctl", "list-users"], text=True)
        return user in output
    except Exception:
        return False

def get_local_time(user):
    try:
        result = subprocess.run(
            ["/usr/bin/timekpra", "--getuserinfo", user], 
            capture_output=True, text=True, check=True, timeout=5
        )
        match = re.search(r'ACTUAL_TIME_LEFT_DAY:\s*(\d+)', result.stdout)
        if match:
            return int(match.group(1))
    except Exception as e:
        logging.error(f"Error reading time for {user}: {e}")
    return None

def set_local_time(user, seconds):
    try:
        subprocess.run(
            ["/usr/bin/timekpra", "--settimeleft", user, "=", str(seconds)], 
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=5
        )
        logging.info(f"Successfully overrode {user}'s local time to {seconds}s")
    except Exception as e:
        logging.error(f"Failed to set local time for {user}: {e}")

def main():
    logging.info("Timekpr Sync Bridge Started.")
    
    while True:
        for user in USERS:
            if not is_user_logged_in(user):
                last_local_balances[user] = None
                continue
                
            current_local_time = get_local_time(user)
            if current_local_time is None:
                continue
                
            if last_local_balances[user] is None:
                last_local_balances[user] = current_local_time
                logging.info(f"Initialized baseline for {user} at {current_local_time}s")
                continue
                
            time_spent_locally = last_local_balances[user] - current_local_time
            
            if time_spent_locally >= 0:
                logging.info(f"Pinging server for {user}... (Spent locally: {time_spent_locally}s)")
                payload = json.dumps({
                    "username": user, 
                    "used_seconds": time_spent_locally, 
                    "hostname": socket.gethostname()
                }).encode('utf-8')
                
                req = urllib.request.Request(
                    SERVER_URL, 
                    data=payload, 
                    headers={
                        'Content-Type': 'application/json',
                        'Accept': 'application/json',
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                    }
                )
                
                try:
                    with urllib.request.urlopen(req, timeout=10) as response:
                        data = json.loads(response.read().decode())
                        global_time_left = data.get("seconds_left")
                        
                        if global_time_left is not None:
                            logging.info(f"Success! Server says {user} has {global_time_left}s (Local is {current_local_time}s)")
                            
                            if abs(global_time_left - current_local_time) > 2:
                                logging.info(f"Mismatch detected! Overriding local PC to {global_time_left}s...")
                                set_local_time(user, global_time_left)
                            
                            last_local_balances[user] = global_time_left
                            
                except urllib.error.HTTPError as e:
                    logging.error(f"HTTP Error {e.code}: {e.reason}")
                except urllib.error.URLError as e:
                    logging.error(f"Network Error: {e.reason}")
                except Exception as e:
                    logging.error(f"Unexpected error: {e}")

        time.sleep(POLL_INTERVAL)

if __name__ == "__main__":
    main()