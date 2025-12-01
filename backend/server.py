import pyodbc
import json
import logging
from datetime import datetime
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Dict, Optional, Any
from llm_client import call_llm

# --- CONFIGURATION LOGGING ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

app = FastAPI(title="Assistant Power BI SQL", version="3.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- 1. CONFIGURATION BDD (A MODIFIER) ---
DB_CONFIG = {
    'server': 'LOCALHOST\\SQLEXPRESS', # Ex: localhost, 192.168.1.10
    'database': 'AdventureWorks',      # Votre base de données
    'username': 'UserReadOnly',        # ⚠️ Utilisez un user en lecture seule !
    'password': 'Password123'
}

# --- 2. PROMPTS SYSTÈME ---

# PROMPT A : Le Routeur & Générateur SQL
# Il décide si on fait du SQL ou de la conversation
SQL_ROUTER_PROMPT = """
Tu es un expert SQL Server (T-SQL). 
Analyse la demande de l'utilisateur.

CAS 1 : C'est une salutation ou du bavardage (ex: "Bonjour", "Merci", "Ça va ?").
-> Réponds UNIQUEMENT le mot-clé : NO_SQL

CAS 2 : C'est une question sur les données.
-> Génère une requête SQL valide.
-> RÈGLES SQL :
   - Réponds UNIQUEMENT par le code SQL brut (pas de markdown ```sql).
   - Utilise TOUJOURS 'TOP 20' pour les listes.
   - Utilise le schéma suivant :
     
     -- Table [Ventes]
     Columns: [Date], [Montant_HT], [ID_Client], [ID_Produit]
     
     -- Table [Clients]
     Columns: [ID_Client], [Nom], [Pays], [Ville]
     
     -- Table [Produits]
     Columns: [ID_Produit], [Nom_Produit], [Categorie]
"""

# PROMPT B : Le Chatbot Conversationnel (Cas NO_SQL)
CHAT_PROMPT = """
Tu es un assistant Power BI amical et professionnel.
Réponds poliment à l'utilisateur. Ne parle pas de technique ou de SQL.
Propose ton aide pour analyser les données.
"""

# PROMPT C : L'Analyste de Données (Cas SQL réussi)
DATA_ANALYSIS_PROMPT = """
Tu es un analyste business expert.
Voici :
1. La question de l'utilisateur.
2. Les données brutes (JSON) issues de la base de données.

Ta mission :
- Réponds à la question en te basant STRICTEMENT sur les données.
- Formate les chiffres (ex: 1 200,00 €).
- Fais une réponse courte et percutante.
- Si les données sont vides, dis "Aucun résultat trouvé pour cette recherche."
"""

# --- MODÈLES ---
class Message(BaseModel):
    role: str
    content: str

class Query(BaseModel):
    prompt: str
    history: Optional[List[Message]] = None

# --- FONCTIONS UTILITAIRES ---
def execute_sql_query(query: str) -> Any:
    """Exécute le SQL et retourne une liste de dictionnaires"""
    conn_str = (
        f"DRIVER={{ODBC Driver 17 for SQL Server}};"
        f"SERVER={DB_CONFIG['server']};"
        f"DATABASE={DB_CONFIG['database']};"
        f"UID={DB_CONFIG['username']};"
        f"PWD={DB_CONFIG['password']}"
    )
    try:
        conn = pyodbc.connect(conn_str)
        cursor = conn.cursor()
        cursor.execute(query)
        
        if cursor.description is None:
            conn.close()
            return "Commande exécutée."
            
        columns = [column[0] for column in cursor.description]
        results = cursor.fetchall()
        
        # Conversion sécurisée (pour gérer les dates non sérialisables par défaut)
        data = []
        for row in results:
            row_dict = {}
            for i, col_name in enumerate(columns):
                val = row[i]
                # Convertir les dates en string pour le JSON
                if isinstance(val, (datetime, datetime.date)):
                    val = val.isoformat()
                row_dict[col_name] = val
            data.append(row_dict)
            
        conn.close()
        return data
    except Exception as e:
        logger.error(f"Erreur SQL: {e}")
        return f"Erreur SQL: {str(e)}"

# --- ENDPOINT CHAT ---
@app.post("/chat")
async def chat(q: Query):
    try:
        logger.info(f"📩 Reçu: {q.prompt}")
        
        # Historique pour le contexte (optionnel)
        history_list = [m.model_dump() for m in q.history] if q.history else []

        # --- ÉTAPE 1 : ROUTAGE & GÉNÉRATION SQL ---
        # Temperature 0 pour être strict sur le SQL ou le mot clé NO_SQL
        llm_response_1 = call_llm(
            user_prompt=q.prompt,
            system_context=SQL_ROUTER_PROMPT,
            conversation_history=history_list[-2:], 
            temperature=0
        )
        
        cleaned_resp = llm_response_1.strip().replace("```sql", "").replace("```", "")
        
        # --- CAS : CONVERSATION PURE (NO_SQL) ---
        if "NO_SQL" in cleaned_resp:
            logger.info("🗣️ Mode Conversation détecté")
            chat_reply = call_llm(
                user_prompt=q.prompt,
                system_context=CHAT_PROMPT,
                conversation_history=history_list,
                temperature=0.7
            )
            return {"reply": chat_reply, "sql_debug": "Mode Conversation"}

        # --- CAS : REQUÊTE DE DONNÉES ---
        logger.info(f"🤖 Mode Data détecté. SQL: {cleaned_resp}")
        
        # Exécution SQL
        raw_data = execute_sql_query(cleaned_resp)
        
        # Gestion erreur SQL
        if isinstance(raw_data, str) and "Erreur" in raw_data:
            return {"reply": f"J'ai eu un souci technique avec la base de données.\n\nMessage: {raw_data}"}

        # --- ÉTAPE 2 : INTERPRÉTATION DES DONNÉES ---
        data_str = json.dumps(raw_data, default=str, ensure_ascii=False)
        
        # Si trop de données, on coupe pour ne pas dépasser la limite du LLM
        if len(data_str) > 10000: 
            data_str = data_str[:10000] + "... (données tronquées)"

        logger.info(f"📊 Données récupérées : {len(raw_data)} lignes")

        final_reply = call_llm(
            user_prompt=f"Question utilisateur: {q.prompt}\n\nDonnées SQL trouvées: {data_str}",
            system_context=DATA_ANALYSIS_PROMPT,
            temperature=0.5 # Equilibre entre rigueur des chiffres et fluidité du texte
        )

        return {
            "reply": final_reply,
            "sql_debug": cleaned_resp # Utile pour voir ce qu'il se passe
        }

    except Exception as e:
        logger.error(f"❌ Crash serveur: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)