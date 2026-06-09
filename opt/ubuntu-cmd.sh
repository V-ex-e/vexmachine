#!/bin/bash
# ==============================================================================
# DYNAMISCHES BARE-METAL SETUP SKRIPT MIT AUTOMATISCHER IP-ERMITTLUNG
# System: Absolut sauberes Ubuntu Server (Clean Install)
# ==============================================================================

set -e

TARGET_DIR="/opt/gbs-tempest"
REPO_URL="https://github.com"

echo "=============================================================================="
echo "🌐 NETZWERK-KONFIGURATION & IP-ABFRAGE"
echo "=============================================================================="

# Erkennt automatisch die primäre IP-Adresse des Servers
DETECTED_IP=$(hostname -I | awk '{print $1}')

echo "Erkannte Server-IP im lokalen Netzwerk: $DETECTED_IP"
read -p "Möchtest du diese IP nutzen? Falls nicht, tippe die gewünschte IP ein und drücke Enter [$DETECTED_IP]: " USER_IP

# Falls der User einfach nur Enter drückt, nutzen wir die automatisch erkannte IP
if [ -z "$USER_IP" ]; then
    USER_IP=$DETECTED_IP
fi

echo "✅ Nutze IP-Adresse für Nginx und SSL-Zertifikat: $USER_IP"
echo "=============================================================================="

echo "=== 1. Systemaktualisierung, Linux-Header & Basistools ==="
sudo apt-get update -y
sudo apt-get upgrade -y
sudo apt-get install -y curl wget git ufw openssl ca-certificates gnupg lsb-release build-essential linux-headers-$(uname -r) dkms

echo "=== 2. NVIDIA Blackwell Treiber & CUDA Repositories einrichten ==="
wget https://nvidia.com
sudo dpkg -i cuda-keyring_1.1-1_all.deb
sudo apt-get update -y

echo "=== 3. NVIDIA Open-Kernel-Treiber & CUDA Toolkit installieren ==="
sudo apt-get install -y nvidia-driver-560-open cuda-toolkit-12-6 nvtop -y

echo "=== 4. NVIDIA Container Toolkit installieren ==="
curl -fsSL https://github.io | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://github.io | \
  sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' | \
  sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt-get update -y
sudo apt-get install -y nvidia-container-toolkit

echo "=== 5. Offizielle Docker-Engine & Compose Installation ==="
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://docker.com | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://docker.com \
  $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update -y
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

sudo nvidia-container-toolkit runtime configure --runtime=docker
sudo systemctl restart docker
sudo usermod -aG docker $USER

echo "=== 6. Firewall (UFW) konfigurieren ==="
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable

echo "=== 7. Projekt-Verzeichnisstruktur vorbereiten & Git klonen ==="
sudo mkdir -p "$TARGET_DIR"
sudo chown -R $USER:$USER "$TARGET_DIR"

TMP_CLONE="/tmp/gbs_git_tmp"
rm -rf "$TMP_CLONE"
mkdir -p "$TMP_CLONE"
git clone "$REPO_URL" "$TMP_CLONE"

if [ -d "$TMP_CLONE/opt" ]; then
    cp -a "$TMP_CLONE/opt/." "$TARGET_DIR/"
else
    cp -a "$TMP_CLONE/." "$TARGET_DIR/"
fi
rm -rf "$TMP_CLONE"

echo "=== 8. Dynamische IP-Ersetzung in der nginx.conf ==="
# Ersetzt den Platzhalter __SERVER_IP__ in deiner nginx.conf mit der tatsächlichen IP
sed -i "s/__SERVER_IP__/$USER_IP/g" "$TARGET_DIR/nginx.conf"

echo "=== 9. Zertifikatsordner erstellen und SSL-Zertifikate generieren ==="
mkdir -p "$TARGET_DIR/certs"
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout "$TARGET_DIR/certs/gbs_tempest.key" \
  -out "$TARGET_DIR/certs/gbs_tempest.crt" \
  -subj "/C=DE/ST=Niedersachsen/L=Diepholz/O=GBS Tempest/CN=chat.gbs-tempest.intern" \
  -addext "subjectAltName = DNS:chat.gbs-tempest.intern, IP:$USER_IP"

echo "=============================================================================="
echo "⚙️ INITIALISIERUNG DES STACKS VIA DOCKER"
echo "=============================================================================="
cd "$TARGET_DIR"

sg docker -c "
  cd '$TARGET_DIR'
  docker compose up --build -d
  sleep 5
  docker compose ps
"

echo "=============================================================================="
echo "🎉 DEPLOYMENT MIT IP $USER_IP ERFOLGREICH ABGESCHLOSSEN!"
echo "=============================================================================="
echo "Bitte starte das System nun einmal final neu mit: sudo reboot"
echo "=============================================================================="
