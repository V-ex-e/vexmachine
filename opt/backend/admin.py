import time
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import List, Dict
from sqlalchemy import create_engine, Column, String, Boolean, Integer, Text, ForeignKey, DateTime
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session, relationship
import datetime
from passlib.context import CryptContext
from .auth import get_current_user, verify_admin_access, UserDB, get_db, pwd_context

# APIRouter initialisieren
router = APIRouter(prefix="/api/v1/admin", tags=["Admin-Zentrale"])

# In-Memory Speicher für den Rate-Limiter (User-ID -> Liste von Zeitstempeln)
RATE_LIMIT_WINDOW = 60  # 1 Minute
RATE_LIMIT_MAX_REQUESTS = 15
user_request_history: Dict[str, List[float]] = {}

# =====================================================================
# ERWEITERTE DATENBANK-MODELLE (Chat History)
# =====================================================================
# Zugriff auf die bestehende Base aus dem ursprünglichen Setup
from .admin import Base, engine, SessionLocal

class ChatMessageDB(Base):
    __tablename__ = "chat_messages"
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    username = Column(String, index=True)
    role = Column(String)  # "user" oder "assistant"
    content = Column(Text, nullable=False)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)

# Tabellen in SQLite anlegen
Base.metadata.create_all(bind=engine)

# =====================================================================
# PYDANTIC MODELLE
# =====================================================================
class PasswordResetRequest(BaseModel):
    new_password: str

class DashboardMetricsResponse(BaseModel):
    total_users: int
    admin_count: int
    chat_access_count: int
    ticket_access_count: int
    total_chat_messages: int

class ChatMessageSchema(BaseModel):
    role: str
    content: str
    timestamp: datetime.datetime

    class Config:
        from_attributes = True

# =====================================================================
# INTERNER RATE-LIMITER MECHANISMUS
# =====================================================================
def check_rate_limit(user: UserDB = Depends(get_current_user)):
    """Prüft, ob ein Benutzer zu viele Anfragen in kurzer Zeit stellt"""
    now = time.time()
    if user.username not in user_request_history:
        user_request_history[user.username] = []
        
    # Filter alte Zeitstempel heraus, die außerhalb des Fensters liegen
    user_request_history[user.username] = [
        t for t in user_request_history[user.username] if now - t < RATE_LIMIT_WINDOW
    ]
    
    if len(user_request_history[user.username]) >= RATE_LIMIT_MAX_REQUESTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate-Limit überschritten. Maximal 15 Anfragen pro Minute erlaubt."
        )
    
    user_request_history[user.username].append(now)
    return True

# =====================================================================
# API ENDPUNKTE
# =====================================================================

# FEATURE 1: Dashboard-Metriken abrufen
@router.get("/metrics", response_model=DashboardMetricsResponse)
async def get_dashboard_metrics(db: Session = Depends(get_db), _=Depends(verify_admin_access)):
    total_users = db.query(UserDB).count()
    admin_count = db.query(UserDB).filter(UserDB.role == "admin").count()
    chat_count = db.query(UserDB).filter(UserDB.has_chat_access == True).count()
    ticket_count = db.query(UserDB).filter(UserDB.has_ticket_access == True).count()
    total_msg = db.query(ChatMessageDB).count()
    
    return {
        "total_users": total_users,
        "admin_count": admin_count,
        "chat_access_count": chat_count,
        "ticket_access_count": ticket_count,
        "total_chat_messages": total_msg
    }

# FEATURE 2: Passwort zurücksetzen durch Admin
@router.put("/users/{username}/reset-password", status_code=status.HTTP_200_OK)
async def admin_reset_password(username: str, data: PasswordResetRequest, db: Session = Depends(get_db), _=Depends(verify_admin_access)):
    user = db.query(UserDB).filter(UserDB.username == username).first()
    if not user:
        raise HTTPException(status_code=404, detail="Benutzer nicht gefunden.")
    
    user.hashed_password = pwd_context.hash(data.new_password)
    db.commit()
    return {"status": "success", "message": f"Passwort für {username} erfolgreich geändert."}

# FEATURE 4: Chat History - Nachricht speichern
@router.post("/chat/history", status_code=status.HTTP_201_CREATED)
async def save_chat_message(msg: ChatMessageSchema, db: Session = Depends(get_db), user: UserDB = Depends(get_current_user), _=Depends(check_rate_limit)):
    new_msg = ChatMessageDB(username=user.username, role=msg.role, content=msg.content)
    db.add(new_msg)
    db.commit()
    return {"status": "saved"}

# FEATURE 4: Chat History - Verlauf laden
@router.get("/chat/history", response_model=List[ChatMessageSchema])
async def get_chat_history(db: Session = Depends(get_db), user: UserDB = Depends(get_current_user)):
    # Lädt die letzten 50 Nachrichten des aktuellen Benutzers
    history = db.query(ChatMessageDB).filter(ChatMessageDB.username == user.username).order_by(ChatMessageDB.timestamp.asc()).limit(50).all()
    return history
