import jwt
import datetime
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel
from sqlalchemy.orm import Session

# WICHTIG: Diese Importe verweisen auf die Modelle und die DB aus deiner admin.py
from .admin import get_db, UserDB, pwd_context

# === JWT KONFIGURATION ===
# Ändere diesen Schlüssel vor dem Live-Gang in eine zufällige, sichere Zeichenkette!
SECRET_KEY = "SUPER_SECRET_GBS_TEMPEST_KEY_2026_BLACKWELL"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 12

router = APIRouter(prefix="/api/v1/auth", tags=["Authentifizierung"])

# OAuth2-Hilfsmittel: Liest das Token automatisch aus dem "Authorization: Bearer <TOKEN>"-Header
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

# =====================================================================
# PYDANTIC API MODELLE
# =====================================================================
class LoginRequest(BaseModel):
    username: str
    password: str

class LoginResponse(BaseModel):
    status: str
    username: str
    role: str
    access_token: str
    token_type: str
    redirect_to: str

# =====================================================================
# JWT & SICHERHEITS-FUNKTIONEN
# =====================================================================

def create_access_token(data: dict):
    """Generiert ein echtes, kryptografisch signiertes JWT mit Ablaufdatum"""
    to_encode = data.copy()
    expire = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt

def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> UserDB:
    """Validiert das Token bei eingehenden API-Aufrufen und liefert den DB-User zurück"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Anmeldung ungültig oder abgelaufen.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        # Dekodiert das Token und prüft die Signatur sowie das Ablaufdatum
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except jwt.PyJWTError:
        raise credentials_exception
        
    # Benutzer in der SQLite-Datenbank suchen
    user = db.query(UserDB).filter(UserDB.username == username).first()
    if user is None:
        raise credentials_exception
    return user

def verify_admin_access(current_user: UserDB = Depends(get_current_user)):
    """Sicherheits-Check, der den Zugriff blockiert, wenn der User kein Admin ist"""
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail="Zugriff verweigert. Administrator-Rechte erforderlich."
        )
    return True

# =====================================================================
# LOGIN ENDPUNKT
# =====================================================================

@router.post("/login", response_model=LoginResponse)
async def login(credentials: LoginRequest, db: Session = Depends(get_db)):
    # 1. Benutzer in der DB suchen
    user = db.query(UserDB).filter(UserDB.username == credentials.username.strip()).first()
    
    # 2. Passwort mit bcrypt überprüfen
    if not user or not pwd_context.verify(credentials.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Ungültiger Benutzername oder Passwort."
        )
    
    # 3. Rechte-Prüfung (Mindestens ein Zugriff oder Admin-Rolle erforderlich)
    if not user.has_chat_access and not user.has_ticket_access and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ihr Account besitzt aktuell keine aktiven Systemberechtigungen."
        )
    
    # 4. Payload für das JWT-Token vorbereiten
    token_data = {
        "sub": user.username,
        "role": user.role,
        "chat": user.has_chat_access,
        "ticket": user.has_ticket_access
    }
    
    # Signiertes Token erstellen
    token = create_access_token(data=token_data)
    
    # 5. Dynamisches Routing für das Frontend festlegen
    if user.role == "admin":
        redirect_route = "/admin-center"
    elif user.has_ticket_access:
        redirect_route = "/ticket-system"
    else:
        redirect_route = "/chat-interface"
        
    return {
        "status": "success",
        "username": user.username,
        "role": user.role,
        "access_token": token,
        "token_type": "bearer",
        "redirect_to": redirect_route
    }
