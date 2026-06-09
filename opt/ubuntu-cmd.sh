#!/usr/bin/env bash
# ==============================================================================
#   ██████╗ ██████╗ ███████╗    ████████╗███████╗███╗   ███╗██████╗ ███████╗███████╗████████╗
#  ██╔════╝ ██╔══██╗██╔════╝    ╚══██╔══╝██╔════╝████╗ ████║██╔══██╗██╔════╝██╔════╝╚══██╔══╝
#  ██║  ███╗██████╔╝███████╗       ██║   █████╗  ██╔████╔██║██████╔╝█████╗  ███████╗   ██║
#  ██║   ██║██╔══██╗╚════██║       ██║   ██╔══╝  ██║╚██╔╝██║██╔═══╝ ██╔══╝  ╚════██║   ██║
#  ╚██████╔╝██████╔╝███████║       ██║   ███████╗██║ ╚═╝ ██║██║     ███████╗███████║   ██║
#   ╚═════╝ ╚═════╝ ╚══════╝       ╚═╝   ╚══════╝╚═╝     ╚═╝╚═╝     ╚══════╝╚══════╝   ╚═╝
#
#   Automated Bare-Metal Ubuntu Deployment
#   NVIDIA + Docker + NVIDIA Container Toolkit + UFW + SSL + Project Deployment
#
# ==============================================================================

set -Eeuo pipefail

TARGET_DIR="/opt/gbs-tempest"
REPO_URL="https://github.com/YOUR_ORG/YOUR_REPO.git"

###############################################################################
# COLORS
###############################################################################

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[1;34m'
NC='\033[0m'

###############################################################################
# FUNCTIONS
###############################################################################

print_header() {
    echo
    echo "=============================================================================="
    echo -e "${BLUE}$1${NC}"
    echo "=============================================================================="
}

success() {
    echo -e "${GREEN}✓ $1${NC}"
}

warn() {
    echo -e "${YELLOW}! $1${NC}"
}

fail() {
    echo -e "${RED}✗ $1${NC}"
    exit 1
}

###############################################################################
# ROOT CHECK
###############################################################################

if [[ $EUID -ne 0 ]]; then
    fail "Please run as root: sudo bash setup.sh"
fi

DEPLOY_USER="${SUDO_USER:-$(logname 2>/dev/null || echo root)}"

###############################################################################
# BANNER
###############################################################################

clear

cat << "EOF"

 ██████╗ ██████╗ ███████╗
██╔════╝ ██╔══██╗██╔════╝
██║  ███╗██████╔╝███████╗
██║   ██║██╔══██╗╚════██║
╚██████╔╝██████╔╝███████║
 ╚═════╝ ╚═════╝ ╚══════╝

████████╗███████╗███╗   ███╗██████╗ ███████╗███████╗████████╗
╚══██╔══╝██╔════╝████╗ ████║██╔══██╗██╔════╝██╔════╝╚══██╔══╝
   ██║   █████╗  ██╔████╔██║██████╔╝█████╗  ███████╗   ██║
   ██║   ██╔══╝  ██║╚██╔╝██║██╔═══╝ ██╔══╝  ╚════██║   ██║
   ██║   ███████╗██║ ╚═╝ ██║██║     ███████╗███████║   ██║
   ╚═╝   ╚══════╝╚═╝     ╚═╝╚═╝     ╚══════╝╚══════╝   ╚═╝

EOF

###############################################################################
# NETWORK CONFIG
###############################################################################

print_header "NETWORK CONFIGURATION"

DETECTED_IP=$(hostname -I | awk '{print $1}')

echo "Detected IP Address: $DETECTED_IP"
echo

read -rp "Use this IP? Press ENTER or type another IP [$DETECTED_IP]: " USER_IP

if [[ -z "$USER_IP" ]]; then
    USER_IP="$DETECTED_IP"
fi

success "Using IP: $USER_IP"

###############################################################################
# SYSTEM UPDATE
###############################################################################

print_header "SYSTEM UPDATE"

apt-get update -y
apt-get upgrade -y

apt-get install -y \
    curl \
    wget \
    git \
    unzip \
    ufw \
    openssl \
    ca-certificates \
    gnupg \
    lsb-release \
    software-properties-common \
    build-essential \
    dkms \
    pciutils \
    apt-transport-https \
    linux-headers-$(uname -r)

success "System updated"

###############################################################################
# NVIDIA DETECTION
###############################################################################

print_header "NVIDIA DETECTION"

NVIDIA_PRESENT=false

if lspci | grep -qi nvidia; then
    NVIDIA_PRESENT=true
    success "NVIDIA GPU detected"
else
    warn "No NVIDIA GPU detected"
fi

###############################################################################
# NVIDIA DRIVER INSTALL
###############################################################################

if [[ "$NVIDIA_PRESENT" == true ]]; then

    print_header "NVIDIA DRIVER INSTALLATION"

    apt-get install -y ubuntu-drivers-common

    RECOMMENDED_DRIVER=$(ubuntu-drivers devices \
        | grep recommended \
        | awk '{print $3}' \
        | head -n1)

    if [[ -z "$RECOMMENDED_DRIVER" ]]; then
        fail "Could not determine recommended NVIDIA driver"
    fi

    echo "Recommended Driver: $RECOMMENDED_DRIVER"

    apt-get install -y "$RECOMMENDED_DRIVER"

    success "NVIDIA driver installed"

    print_header "CUDA TOOLKIT"

    apt-get install -y nvidia-cuda-toolkit

    success "CUDA installed"

fi

###############################################################################
# DOCKER INSTALL
###############################################################################

print_header "DOCKER INSTALLATION"

install -m 0755 -d /etc/apt/keyrings

curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
    | gpg --dearmor \
    -o /etc/apt/keyrings/docker.gpg

chmod a+r /etc/apt/keyrings/docker.gpg

echo \
"deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu \
$(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
| tee /etc/apt/sources.list.d/docker.list >/dev/null

apt-get update -y

apt-get install -y \
    docker-ce \
    docker-ce-cli \
    containerd.io \
    docker-buildx-plugin \
    docker-compose-plugin

systemctl enable docker
systemctl start docker

success "Docker installed"

###############################################################################
# NVIDIA CONTAINER TOOLKIT
###############################################################################

if [[ "$NVIDIA_PRESENT" == true ]]; then

    print_header "NVIDIA CONTAINER TOOLKIT"

    curl -fsSL \
        https://nvidia.github.io/libnvidia-container/gpgkey \
        | gpg --dearmor \
        -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg

    curl -s -L \
        https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
        | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
        > /etc/apt/sources.list.d/nvidia-container-toolkit.list

    apt-get update -y

    apt-get install -y nvidia-container-toolkit

    nvidia-ctk runtime configure --runtime=docker

    systemctl restart docker

    success "NVIDIA Container Toolkit installed"

fi

###############################################################################
# USER PERMISSIONS
###############################################################################

print_header "DOCKER USER PERMISSIONS"

usermod -aG docker "$DEPLOY_USER" || true

success "Added $DEPLOY_USER to docker group"

###############################################################################
# FIREWALL
###############################################################################

print_header "UFW FIREWALL"

ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp

ufw --force enable

success "Firewall configured"

###############################################################################
# CLONE PROJECT
###############################################################################

print_header "PROJECT DEPLOYMENT"

mkdir -p "$TARGET_DIR"

chown -R "$DEPLOY_USER:$DEPLOY_USER" "$TARGET_DIR"

TMP_CLONE="/tmp/gbs-tempest-clone"

rm -rf "$TMP_CLONE"

git clone "$REPO_URL" "$TMP_CLONE"

if [[ -d "$TMP_CLONE/opt" ]]; then
    cp -a "$TMP_CLONE/opt/." "$TARGET_DIR/"
else
    cp -a "$TMP_CLONE/." "$TARGET_DIR/"
fi

rm -rf "$TMP_CLONE"

success "Repository deployed"

###############################################################################
# NGINX CONFIG
###############################################################################

print_header "NGINX CONFIGURATION"

if [[ -f "$TARGET_DIR/nginx.conf" ]]; then
    sed -i "s/__SERVER_IP__/$USER_IP/g" "$TARGET_DIR/nginx.conf"
    success "IP replaced in nginx.conf"
else
    warn "nginx.conf not found"
fi

###############################################################################
# SSL CERTIFICATE
###############################################################################

print_header "SELF-SIGNED SSL CERTIFICATE"

mkdir -p "$TARGET_DIR/certs"

openssl req \
    -x509 \
    -nodes \
    -days 365 \
    -newkey rsa:4096 \
    -keyout "$TARGET_DIR/certs/gbs_tempest.key" \
    -out "$TARGET_DIR/certs/gbs_tempest.crt" \
    -subj "/C=DE/ST=Niedersachsen/L=Diepholz/O=GBS Tempest/CN=chat.gbs-tempest.intern" \
    -addext "subjectAltName=DNS:chat.gbs-tempest.intern,IP:$USER_IP"

success "SSL certificate generated"

###############################################################################
# NVIDIA TEST
###############################################################################

if [[ "$NVIDIA_PRESENT" == true ]]; then

    print_header "NVIDIA VALIDATION"

    if command -v nvidia-smi >/dev/null 2>&1; then
        nvidia-smi || true
    fi

    docker run --rm --gpus all \
        nvidia/cuda:12.9.0-base-ubuntu24.04 \
        nvidia-smi || true

fi

###############################################################################
# DOCKER COMPOSE
###############################################################################

print_header "STARTING STACK"

cd "$TARGET_DIR"

docker compose up --build -d

sleep 5

docker compose ps

###############################################################################
# FINISHED
###############################################################################

echo
echo "=============================================================================="
echo "🎉 DEPLOYMENT COMPLETED SUCCESSFULLY"
echo "=============================================================================="
echo
echo "IP Address : $USER_IP"
echo "Project    : $TARGET_DIR"
echo "Docker     : Installed"
echo "Firewall   : Active"
echo "SSL Cert   : Generated"
echo

if [[ "$NVIDIA_PRESENT" == true ]]; then
    echo "NVIDIA     : Installed"
    echo "CUDA        : Installed"
    echo "Toolkit     : Installed"
fi

echo
echo "Recommended:"
echo "sudo reboot"
echo
echo "=============================================================================="
