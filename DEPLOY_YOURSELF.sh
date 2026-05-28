# Visions Talents — Self-Deployment Guide
# =========================================
# Follow these steps IN ORDER. Each one is explained in plain English.
# Copy-paste each command exactly as written.
# If a step fails, stop and ask Claude what went wrong.

# ══════════════════════════════════════════════════════════════
# PART 1: RENT A SERVER (do this on a website, not a terminal)
# ══════════════════════════════════════════════════════════════

# 1. Go to https://www.hetzner.com/cloud
# 2. Create an account and log in
# 3. Click "Create Server"
# 4. Choose:
#      Location:     Helsinki or Nuremberg (good for GDPR)
#      Image:        Ubuntu 22.04
#      Type:         CX22 (2 vCPU, 4GB RAM) — about €5/month
#      SSH Key:      See step below to create one
# 5. Click "Create & Buy Now"
# 6. You will get an IP address like 65.21.100.200 — save this

# To create an SSH key (on your laptop):
#   Mac/Linux: open Terminal, type:  ssh-keygen -t ed25519
#   Windows:   open PowerShell, type: ssh-keygen -t ed25519
#   Press Enter for all questions. Then copy the key:
#   Mac/Linux: cat ~/.ssh/id_ed25519.pub
#   Windows:   type %USERPROFILE%\.ssh\id_ed25519.pub
#   Paste that text into the Hetzner SSH key field


# ══════════════════════════════════════════════════════════════
# PART 2: CONNECT TO YOUR SERVER
# ══════════════════════════════════════════════════════════════

# Open your Terminal (Mac) or PowerShell (Windows) and type:
# Replace 65.21.100.200 with YOUR server's actual IP address

ssh root@65.21.100.200

# You should see a welcome message from Ubuntu. You are now
# controlling your server. Every command below runs ON the server.


# ══════════════════════════════════════════════════════════════
# PART 3: INSTALL DOCKER (one-time setup, ~3 minutes)
# ══════════════════════════════════════════════════════════════

# Update the server's software list
apt-get update -y

# Install Docker (the container system)
curl -fsSL https://get.docker.com | sh

# Install Docker Compose (the "run everything at once" tool)
apt-get install -y docker-compose-plugin

# Verify Docker works
docker --version
# Should show something like: Docker version 25.0.0


# ══════════════════════════════════════════════════════════════
# PART 4: UPLOAD YOUR FILES (run on YOUR LAPTOP, not server)
# ══════════════════════════════════════════════════════════════

# Open a NEW terminal on your laptop (keep the server one open)
# Navigate to where you saved the zip file, then:

# Mac/Linux:
scp visions_refactored_complete.zip root@65.21.100.200:/root/

# Windows PowerShell:
# scp visions_refactored_complete.zip root@65.21.100.200:/root/

# Go back to your server terminal and unzip:
cd /root
apt-get install -y unzip
unzip visions_refactored_complete.zip
cd visions_refactored/backend


# ══════════════════════════════════════════════════════════════
# PART 5: CREATE YOUR .env FILE (your secret configuration)
# ══════════════════════════════════════════════════════════════

# This creates the file. The text between << and EOF is the content.
cat > .env << 'EOF'
# Database — PostgreSQL connection
DATABASE_URL=postgresql://visions:CHANGE_THIS_PASSWORD@db:5432/visions_payroll
POSTGRES_DB=visions_payroll
POSTGRES_USER=visions
POSTGRES_PASSWORD=CHANGE_THIS_PASSWORD

# Security — generate a random secret key
# To generate one, run: python3 -c "import secrets; print(secrets.token_hex(32))"
SECRET_KEY=PASTE_YOUR_GENERATED_KEY_HERE

# Your domain name (after you set up DNS)
DOMAIN=payroll.visionstalents.com

# Redis (leave as-is — this is internal to Docker)
REDIS_URL=redis://redis:6379/0

# Environment
ENVIRONMENT=production
ALLOWED_ORIGINS=https://payroll.visionstalents.com
EOF

# NOW EDIT THE FILE to replace the placeholder values:
nano .env
# Use arrow keys to navigate, edit the three CHANGE_THIS values
# When done: press Ctrl+X, then Y, then Enter to save


# ══════════════════════════════════════════════════════════════
# PART 6: CREATE docker-compose.yml
# ══════════════════════════════════════════════════════════════

cat > docker-compose.yml << 'EOF'
version: "3.9"

services:

  db:
    image: postgres:16-alpine
    restart: always
    environment:
      POSTGRES_DB:       ${POSTGRES_DB}
      POSTGRES_USER:     ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER}"]
      interval: 10s
      timeout: 5s
      retries: 5

  redis:
    image: redis:7-alpine
    restart: always
    volumes:
      - redisdata:/data

  api:
    build:
      context: .
      dockerfile: Dockerfile
    restart: always
    env_file: .env
    ports:
      - "8000:8000"
    depends_on:
      db:
        condition: service_healthy
    command: uvicorn app.api.main:app --host 0.0.0.0 --port 8000

  worker:
    build:
      context: .
      dockerfile: Dockerfile
    restart: always
    env_file: .env
    depends_on:
      - db
      - redis
    command: celery -A app.tasks.scheduled worker --loglevel=info

  scheduler:
    build:
      context: .
      dockerfile: Dockerfile
    restart: always
    env_file: .env
    depends_on:
      - redis
    command: celery -A app.tasks.scheduled beat --loglevel=info

  nginx:
    image: nginx:alpine
    restart: always
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./nginx.conf:/etc/nginx/conf.d/default.conf:ro
      - certbot_www:/var/www/certbot:ro
      - certbot_ssl:/etc/letsencrypt:ro
    depends_on:
      - api

  certbot:
    image: certbot/certbot
    volumes:
      - certbot_www:/var/www/certbot
      - certbot_ssl:/etc/letsencrypt
    command: certonly --webroot -w /var/www/certbot
             --email admin@visionstalents.com
             -d payroll.visionstalents.com
             --agree-tos --non-interactive

volumes:
  pgdata:         # THIS IS YOUR DATABASE — NEVER DELETE THIS
  redisdata:
  certbot_www:
  certbot_ssl:
EOF


# ══════════════════════════════════════════════════════════════
# PART 7: CREATE Dockerfile
# ══════════════════════════════════════════════════════════════

cat > Dockerfile << 'EOF'
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EOF


# ══════════════════════════════════════════════════════════════
# PART 8: CREATE nginx.conf (the front door)
# ══════════════════════════════════════════════════════════════

cat > nginx.conf << 'EOF'
server {
    listen 80;
    server_name payroll.visionstalents.com;

    # Used for SSL certificate verification
    location /.well-known/acme-challenge/ {
        root /var/www/certbot;
    }

    # Redirect all HTTP to HTTPS
    location / {
        return 301 https://$host$request_uri;
    }
}

server {
    listen 443 ssl;
    server_name payroll.visionstalents.com;

    ssl_certificate     /etc/letsencrypt/live/payroll.visionstalents.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/payroll.visionstalents.com/privkey.pem;

    # Serve the frontend HTML app
    root /app/frontend;
    index index.html;

    # Forward API calls to FastAPI
    location /api/ {
        proxy_pass http://api:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # Everything else serves the HTML app
    location / {
        try_files $uri $uri/ /index.html;
    }
}
EOF


# ══════════════════════════════════════════════════════════════
# PART 9: CREATE THE DATABASE TABLES (run this once)
# ══════════════════════════════════════════════════════════════

# Start just the database first
docker compose up -d db redis
sleep 10  # Wait for database to be ready

# Run the migration — this creates all the tables
docker compose run --rm api alembic upgrade head

# You should see:
# INFO  Running upgrade -> 0001, Create all tables — initial migration


# ══════════════════════════════════════════════════════════════
# PART 10: START EVERYTHING
# ══════════════════════════════════════════════════════════════

docker compose up -d --build

# Check everything started
docker compose ps

# You should see 6 services all showing "running" or "Up"

# Watch the logs to confirm no errors
docker compose logs api --tail=30

# If all is well, visit https://payroll.visionstalents.com


# ══════════════════════════════════════════════════════════════
# HOW TO UPDATE THE APP (every time Claude gives you new code)
# ══════════════════════════════════════════════════════════════

# 1. On your LAPTOP — upload the new zip:
#    scp visions_refactored_complete.zip root@65.21.100.200:/root/

# 2. On the SERVER:
cd /root
unzip -o visions_refactored_complete.zip

# 3. Rebuild only the app containers (NOT the database):
docker compose up -d --build --no-deps api worker scheduler nginx

# 4. If there are new database columns, run migrations:
docker compose exec api alembic upgrade head

# 5. Verify it works:
docker compose logs api --tail=20


# ══════════════════════════════════════════════════════════════
# DAILY BACKUP (set up once, runs automatically forever)
# ══════════════════════════════════════════════════════════════

# Create backup folder
mkdir -p /root/backups

# Open the cron scheduler
crontab -e
# It will open a text editor. Add this line at the bottom:
# 0 2 * * * docker exec visions_refactored-db-1 pg_dump -U visions visions_payroll > /root/backups/db_$(date +\%Y\%m\%d).sql
# Then save and close (Ctrl+X, Y, Enter in nano)

# To manually test a backup right now:
docker exec visions_refactored-db-1 pg_dump -U visions visions_payroll > /root/backups/test_backup.sql
ls -lh /root/backups/test_backup.sql
# Should show a file of several kilobytes


# ══════════════════════════════════════════════════════════════
# WHAT TO DO IF SOMETHING GOES WRONG
# ══════════════════════════════════════════════════════════════

# See error logs:
docker compose logs api --tail=50
docker compose logs db  --tail=20

# Restart everything:
docker compose restart

# Check disk space (if things stop working):
df -h

# Check memory:
free -h

# If a container keeps crashing, check its logs:
docker compose logs worker --tail=30
