from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams, PointStruct, Filter, FieldCondition, MatchValue
import requests
import pandas as pd
import io
import uuid
from fastapi.responses import StreamingResponse
from typing import Optional
from .admin import get_db, UserDB, pwd_context  # Importiert DB-Anbindung aus dem Admin-Skript

app = FastAPI()

# CORS aktivieren, damit alle LAN-Clients zugreifen dürfen
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Interne Container-Verbindungen über das Docker-Netzwerk
qdrant_client = QdrantClient(host="qdrant", port=6333)
VLLM_URL = "http://vllm:8000/v1/chat/completions"

# Collections beim Start automatisch erzeugen falls nicht vorhanden
for col in ["chat_logs", "tickets"]:
    try:
        qdrant_client.get_collection(collection_name=col)
    except Exception:
        qdrant_client.create_collection(
            collection_name=col,
            vectors_config=VectorParams(size=1, distance=Distance.COSINE) # Payload-Modus ohne Embedding-Zwang
        )

class LoginPayload(BaseModel):
    username: str
    password: str

# Erweitertes Datenmodell für die Inferenz (Jetzt inklusive chat_key)
class ChatPayload(BaseModel):
    username: str     # Wer sendet die Nachricht?
    chat_key: str     # Zu welchem Chat-Verlauf gehört die Nachricht?
    prompt: str
    mode: str
    image_base64: Optional[str] = None

# Neues Modell für das Umbenennen von Chats
class RenameChatPayload(BaseModel):
    username: str
    old_chat_key: str
    new_chat_key: str


# --- 1. LOGIN BACKEND ---
@app.post("/api/v1/login")
async def login(payload: LoginPayload):
    if payload.username == "matz" and payload.password == "admin123":
        return {"access_token": "ONLINE_RACK_TOKEN_5U", "username": "matz"}
    raise HTTPException(status_code=401, detail="Falscher Nutzername oder Passwort.")


# --- 2. INFERENZ ROUTER MIT BILD-SUPPORT & CHAT-SPEICHERUNG ---
@app.post("/api/v1/chat-inference")
async def chat_inference(payload: ChatPayload):
    system_prompt = "Du bist GBS Tempest AI."
    if payload.mode == "text_only":
        system_prompt += " Antworte präzise auf Textbasis."
    
    messages = [{"role": "system", "content": system_prompt}]
    
    # Vision Support falls Base64 Bild mitgesendet wird
    if payload.image_base64 and payload.mode in ["both", "vision_only"]:
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": payload.prompt or "Analysiere das Bild."},
                {"type": "image_url", "image_url": {"url": payload.image_base64}}
            ]
        })
    else:
        messages.append({"role": "user", "content": payload.prompt})
        
    try:
        response = requests.post(VLLM_URL, json={
            "model": "Qwen/Qwen2-VL-7B-Instruct-AWQ",
            "messages": messages,
            "max_tokens": 1024
        }, timeout=90)
        
        ai_response = response.json()["choices"][0]["message"]["content"]
        
        # 1. User-Eintrag (inklusive potentiellem Bild) in Qdrant sichern
        qdrant_client.upsert(
            collection_name="chat_logs",
            points=[PointStruct(
                id=str(uuid.uuid4()),
                vector=[0.0],
                payload={
                    "username": payload.username,
                    "chat_key": payload.chat_key,
                    "sender": "user",
                    "prompt": payload.prompt,
                    "image_base64": payload.image_base64
                }
            )]
        )
        
        # 2. KI-Antwort in Qdrant sichern
        qdrant_client.upsert(
            collection_name="chat_logs",
            points=[PointStruct(
                id=str(uuid.uuid4()),
                vector=[0.0],
                payload={
                    "username": payload.username,
                    "chat_key": payload.chat_key,
                    "sender": "ai",
                    "prompt": payload.prompt, # Referenz zum Prompt halten
                    "output": ai_response
                }
            )]
        )
        
        return {"output": ai_response}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Inferenz-Fehler: {str(e)}")


# --- 3. CHAT-HISTORIE FÜR SPEZIFISCHEN NUTZER & CHAT-KEY LADEN ---
@app.get("/api/v1/chats/{username}/{chat_key}")
async def get_chat_messages(username: str, chat_key: str):
    try:
        # Filtert exakt nach Benutzer UND dem ausgewählten Chat-Fenster
        result, _ = qdrant_client.scroll(
            collection_name="chat_logs",
            scroll_filter=Filter(
                must=[
                    FieldCondition(key="username", match=MatchValue(value=username)),
                    FieldCondition(key="chat_key", match=MatchValue(value=chat_key))
                ]
            ),
            limit=100
        )
        
        # Datensätze extrahieren und sortiert aufbereiten
        messages = [point.payload for point in result]
        return messages
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Fehler beim Laden des Verlaufs: {str(e)}")

# --- User Chats mit Sidebar synchronisieren (REPARIERT) ---
@app.get("/api/v1/chats/{username}/keys", tags=["KI-Chat"])
async def get_unique_chat_keys(username: str):
    """Holt alle einzigartigen Chat-Verläufe eines Nutzers für die Sidebar."""
    try:
        # KORREKTUR: FieldCondition sauber in Filter(must=[...]) verpackt!
        result, _ = qdrant_client.scroll(
            collection_name="chat_logs",
            scroll_filter=Filter(
                must=[
                    FieldCondition(key="username", match=MatchValue(value=username))
                ]
            ),
            limit=500,
            with_payload=True
        )
        # Alle chat_keys sammeln und Duplikate eliminieren (Set)
        unique_keys = list(set([point.payload["chat_key"] for point in result if "chat_key" in point.payload]))
        # "Aktueller Chat" filtern, da er statisch oben steht
        if "Aktueller Chat" in unique_keys:
            unique_keys.remove("Aktueller Chat")
        return unique_keys
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))



# --- 4. SPEZIFISCHEN CHAT-KEY KOMPLETT LÖSCHEN ---
@app.delete("/api/v1/chats/{username}/{chat_key}")
async def delete_chat(username: str, chat_key: str):
    try:
        qdrant_client.delete(
            collection_name="chat_logs",
            points_selector=Filter(
                must=[
                    FieldCondition(key="username", match=MatchValue(value=username)),
                    FieldCondition(key="chat_key", match=MatchValue(value=chat_key))
                ]
            )
        )
        return {"status": "deleted", "chat_key": chat_key}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Fehler beim Löschen: {str(e)}")


# --- 5. CHAT UMBENNEN (ÜBERSCHREIBT CHAT-KEY IN ALLEN PAYLOADS) ---
@app.post("/api/v1/chats/rename")
async def rename_chat(payload: RenameChatPayload):
    try:
        # Alle Punkte des alten Chats holen
        points, _ = qdrant_client.scroll(
            collection_name="chat_logs",
            scroll_filter=Filter(
                must=[
                    FieldCondition(key="username", match=MatchValue(value=payload.username)),
                    FieldCondition(key="chat_key", match=MatchValue(value=payload.old_chat_key))
                ]
            ),
            limit=500
        )
        
        # Updates mit neuem Chat-Key in Qdrant einspielen
        for point in points:
            updated_payload = point.payload
            updated_payload["chat_key"] = payload.new_chat_key
            qdrant_client.upsert(
                collection_name="chat_logs",
                points=[PointStruct(id=point.id, vector=[0.0], payload=updated_payload)]
            )
            
        return {"status": "renamed", "old": payload.old_chat_key, "new": payload.new_chat_key}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Fehler beim Umbenennen: {str(e)}")


# --- NEUE DATENMODELLE FÜR DIE KI-TICKET-ANALYSE ---

class CompanyTicketImport(BaseModel):
    title: str
    description: str
    category: Optional[str] = "Allgemein"
    created_by: str

class BulkImportPayload(BaseModel):
    tickets: List[CompanyTicketImport]

# --- API ENDPUNKTE FÜR TICKET-DATENBANK ---

@app.post("/api/v1/tickets/bulk-import", tags=["Ticket-System"])
async def bulk_import_tickets(payload: BulkImportPayload):
    """Importiert die gesamte Firmen-Ticketdatenbank in Qdrant."""
    points = []
    for t in payload.tickets:
        ticket_id = str(uuid.uuid4())
        ticket_data = {
            "id": ticket_id,
            "title": t.title,
            "description": t.description,
            "category": t.category,
            "status": "aktiv",  # Als aktives Ticket markieren
            "created_by": t.created_by,
            # Standardmäßig leere KI-KPIs, bis die Analyse läuft
            "ki_analysis": {
                "geraete_pro_stunde": "Wird analysiert...",
                "lieferdatum": "Wird analysiert...",
                "aktuelle_lage": "Wartend",
                "fortschritt_prozent": 0,
                "ki_beschreibung": "Ticket wartet auf KI-Auswertung."
            }
        }
        points.append(
            PointStruct(id=ticket_id, vector=[0.0], payload=ticket_data)
        )
    
    try:
        qdrant_client.upsert(collection_name="tickets", points=points)
        return {"success": True, "imported_count": len(points)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Massenimport fehlgeschlagen: {str(e)}")


@app.post("/api/v1/tickets/{ticket_id}/analyze", tags=["Ticket-System"])
async def analyze_ticket_with_ai(ticket_id: str):
    """KI (vLLM) analysiert das Ticket und schätzt/berechnet KPIs."""
    # 1. Ticket aus Qdrant holen
    try:
        res = qdrant_client.retrieve(collection_name="tickets", ids=[ticket_id])
        # KORREKTUR: Erst prüfen ob die Liste leer ist, erst danach auf res[0] zugreifen!
        if not res:
            raise HTTPException(status_code=404, detail="Ticket nicht gefunden")
        ticket = res[0].payload
    except Exception as e:
        if isinstance(e, HTTPException):
            raise e
        raise HTTPException(status_code=500, detail=str(e))
        
    # 2. Prompt für vLLM bauen (Zwingt die KI zu sauberem JSON-Output)
    prompt = f"""
    Analysiere folgendes Firmen-Ticket detailgetreu. 
    Extrahiere alle wichtigen Daten. Wenn keine genauen Angaben (wie Geräteeinträge 
    oder Zeit) im Ticket stehen, SCHÄTZE die Werte mathematisch plausibel anhand der 
    Beschreibung ab!
    
    Ticket-Titel: {ticket['title']}
    Beschreibung: {ticket['description']}
    
    Antworte AUSSCHLIESSLICH im folgenden JSON-Format ohne Markdown-Blöcke:
    {{
        "geraete_pro_stunde": "Wert oder Schätzung (z.B. '45 Geräte/Std')",
        "lieferdatum": "Datum oder Zeitraum (z.B. '14.06.2026' oder 'Unbekannt')",
        "aktuelle_lage": "Zusammenfassung der aktuellen Lage (kurz)",
        "fortschritt_prozent": Zahl_zwischen_0_und_100,
        "ki_beschreibung": "Deine kurze analytische Zusammenfassung und Begründung der Schätzung."
    }}
    """
    
    # 3. vLLM Container abfragen
    try:
        vllm_response = requests.post(
            VLLM_URL,
            json={
                "model": "local-model",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2
            },
            timeout=30
        )
        ai_content = vllm_response.json()['choices'][0]['message']['content'].strip()
        
        if "```" in ai_content:
            ai_content = ai_content.split("```")[1].replace("json", "").strip()
        
        ki_kpis = json.loads(ai_content)
    except Exception:
        # Fallback bei Timeout/Fehler der KI-Inferenz
        ki_kpis = {
            "geraete_pro_stunde": "Schätzung nicht möglich",
            "lieferdatum": "Unbekannt",
            "aktuelle_lage": "Fehler bei KI-Inferenz",
            "fortschritt_prozent": 25,
            "ki_beschreibung": "Die vLLM-Engine lieferte keine gültigen Daten."
        }
        
    # 4. Analysiertes Ticket zurück in Qdrant speichern
    ticket["ki_analysis"] = ki_kpis
    ticket["status"] = "aktiv"
    
    qdrant_client.upsert(
        collection_name="tickets",
        points=[PointStruct(id=ticket_id, vector=[0.0], payload=ticket)]
    )
    
    # Das aktualisierte Ticket live an das Frontend pushen
    await manager.send_personal_message(
        {"event": "ticket_updated", "ticket": ticket},
        username=ticket["created_by"]
    )
    
    return {"success": True, "ki_analysis": ki_kpis}


@app.get("/api/v1/tickets/active/{username}", tags=["Ticket-System"])
async def get_active_tickets(username: str):
    """Holt alle aktiven Tickets für das Frontend."""
    try:
        # KORREKTUR: Das Tupel sauber mit points, _ abfangen, damit die Liste extrahiert wird!
        points, _ = qdrant_client.scroll(
            collection_name="tickets",
            scroll_filter=Filter(
                must=[
                    FieldCondition(key="status", match=MatchValue(value="aktiv")),
                    FieldCondition(key="created_by", match=MatchValue(value=username))
                ]
            ),
            limit=100,
            with_payload=True
        )
        return [point.payload for point in points]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

        
# FastAPI Live Ticket Websocket inject
# --- 1. WEBSOCKET VERBINDUNGS-MANAGER ---
class ConnectionManager:
    def __init__(self):
        # Struktur: {username: [list_of_websockets]}
        self.active_connections: Dict[str, List[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, username: str):
        await websocket.accept()
        if username not in self.active_connections:
            self.active_connections[username] = []
        self.active_connections[username].append(websocket)

    def disconnect(self, websocket: WebSocket, username: str):
        if username in self.active_connections:
            self.active_connections[username].remove(websocket)
            if not self.active_connections[username]:
                del self.active_connections[username]

    async def send_personal_message(self, message: dict, username: str):
        """Sendet Daten exakt an die Frontends eines bestimmten Benutzers."""
        if username in self.active_connections:
            for connection in self.active_connections[username]:
                try:
                    await connection.send_json(message)
                except Exception:
                    pass # Fehlerhafte Verbindungen werden beim Disconnect bereinigt

manager = ConnectionManager()

# --- 2. DER WEBSOCKET ENDPUNKT ---
@app.websocket("/ws/{username}")
async def websocket_endpoint(websocket: WebSocket, username: str):
    await manager.connect(websocket, username)
    try:
        while True:
            # Hält die Verbindung offen und wartet auf eventuelle Client-Pings
            data = await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket, username)
