import os
from openai import OpenAI
from dotenv import load_dotenv
from typing import List, Dict, Optional

# Charge les variables du fichier .env
load_dotenv()

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

def call_llm(
    user_prompt: str, 
    system_context: str, 
    conversation_history: Optional[List[Dict[str, str]]] = None,
    temperature: float = 0.3, # Paramètre ajouté pour contrôler la créativité
    model: str = "gpt-4o-mini"
) -> str:
    """
    Appelle le LLM avec flexibilité sur la température.
    - temperature 0 : Pour le code SQL (zéro erreur, strict)
    - temperature 0.7 : Pour la conversation naturelle
    """
    try:
        # Construction des messages
        messages = [{"role": "system", "content": system_context}]
        
        # Ajouter l'historique (limité aux 6 derniers messages pour garder du contexte sans surcharger)
        if conversation_history:
            messages.extend(conversation_history[-6:])
        
        # Ajouter le message actuel
        messages.append({"role": "user", "content": user_prompt})
        
        # Appel à l'API OpenAI
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature, 
            max_tokens=2000,
            top_p=0.9
        )
        
        return response.choices[0].message.content
        
    except Exception as e:
        error_msg = str(e)
        if "api_key" in error_msg.lower():
            return "⚠️ **Erreur d'authentification**\n\nVérifiez votre clé API dans le fichier .env"
        else:
            return f"⚠️ **Erreur API**\n\n{error_msg}"