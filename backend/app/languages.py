"""Fixed voice copy. The caller never controls the senior's language."""

import os
import secrets
from xml.etree import ElementTree as ET

LOCALES = {"en": "en-US", "te": "te-IN", "hi": "hi-IN", "es": "es-ES"}
OUTAGE = {
    "en": "Safety checks are unavailable. Hang up and call back using a trusted number.",
    "te": "భద్రతా తనిఖీలు అందుబాటులో లేవు. ఫోన్ పెట్టేసి మీకు తెలిసిన నంబరుకు తిరిగి కాల్ చేయండి.",
    "hi": "सुरक्षा जाँच उपलब्ध नहीं है। फ़ोन काटें और भरोसेमंद नंबर पर वापस कॉल करें।",
    "es": "La verificación de seguridad no está disponible. Cuelgue y llame a un número de confianza.",
}


def selected(key):
    code = os.getenv(key, "en").strip().lower()
    if code not in LOCALES:
        raise RuntimeError(f"Unsupported language for {key}")
    return code


def auto():
    return os.getenv("VOICE_AUTO_DETECT") == "1"


def detected(tag, current):
    if not auto() or not isinstance(tag, str):
        return current
    code = tag.lower().split("-")[0]
    return code if code in LOCALES else current


def configure(relay, *, coach=False):
    code = selected("SENIOR_LANGUAGE" if coach else "VOICE_LANGUAGE")
    caller = selected("VOICE_LANGUAGE")
    if not auto() and code == caller == "en":
        return
    relay.attrib.update(
        ttsProvider="Google", ttsLanguage=LOCALES[code], transcriptionLanguage="multi" if auto() else LOCALES[caller]
    )
    if auto():
        relay.attrib.update(transcriptionProvider="Deepgram", speechModel="nova-3-general")
    if not coach and auto():
        for locale in LOCALES.values():
            ET.SubElement(relay, "Language", code=locale, ttsProvider="Google")


def voice(code):
    return {"lang": LOCALES[code]} if auto() or code != "en" else {}


# Keys are internal events, never arbitrary model output.
COPY = {
    "te": {
        "greeting": "నమస్కారం. నేను ఆటోమేటిక్ కాల్ సహాయకుడిని. మీ పేరు, మీరు ఎందుకు ఫోన్ చేశారో చెప్పగలరా?",
        "fallback": "క్షమించండి, మళ్లీ చెబుతారా?",
        "reprompt": "హలో, వినిపిస్తోందా? ఎందుకు ఫోన్ చేశారో చెప్పండి.",
        "contain": "క్షమించండి, మీరు మాట్లాడాలనుకున్న వ్యక్తి ఇప్పుడు అందుబాటులో లేరు. నమస్కారం.",
        "safe": "మీ గుర్తింపును నిర్ధారించడానికి కుటుంబ రహస్య సంఖ్యను కీప్యాడ్ మీద నొక్కి, ఆపై హాష్ నొక్కండి.",
        "clarify": "వారితో మీకు ఎలా పరిచయం? దీన్ని మరో విధంగా నిర్ధారించగలమా?",
        "repeat": "దయచేసి ఈ పదాలను అదే క్రమంలో చెప్పండి",
        "words": "ఆకు నది పువ్వు గాలి నీరు చెట్టు ఇల్లు పాలు భూమి ఆకాశం పుస్తకం తోట పాట చేప పండు",
        "credentials_otp": "కోడ్ లేదా పిన్ చెప్పకండి.",
        "suspicious_payment": "డబ్బు పంపకండి. గిఫ్ట్ కార్డులు కొనకండి.",
        "remote_access": "యాప్ ఇన్‌స్టాల్ చేయకండి. స్క్రీన్ చూపించకండి.",
        "secrecy": "రహస్యంగా ఉంచమంటే జాగ్రత్త.",
        "urgency_threat": "తొందరపడకండి. ఇది మోసం కావచ్చు.",
        "nine": "తొమ్మిది నొక్కండి.",
        "hang": "ఫోన్ పెట్టేయండి.",
        "review": "జాగ్రత్త. ఈ కాల్ అనుమానాస్పదంగా ఉంది. కోడ్ చెప్పకండి. డబ్బు పంపకండి.",
        "clear": "కాల్ పరిశీలించాం. అయినా కోడ్ చెప్పకండి. డబ్బు పంపకండి.",
    },
    "hi": {
        "greeting": "नमस्ते। मैं एक स्वचालित कॉल सहायक हूँ। आपका नाम क्या है और आपने किसलिए फ़ोन किया है?",
        "fallback": "माफ़ कीजिए, फिर से बताएँगे?",
        "reprompt": "हैलो, क्या आप सुन रहे हैं? कृपया कॉल का कारण बताइए।",
        "contain": "माफ़ कीजिए, जिनसे आप बात करना चाहते हैं वे अभी उपलब्ध नहीं हैं। नमस्ते।",
        "safe": "पहचान की पुष्टि के लिए कीपैड पर परिवार का गुप्त अंक कोड डालें और फिर हैश दबाएँ।",
        "clarify": "आप उन्हें कैसे जानते हैं? क्या हम किसी और तरह से इसकी पुष्टि कर सकते हैं?",
        "repeat": "कृपया इन शब्दों को इसी क्रम में दोहराएँ",
        "words": "पत्ता नदी फूल हवा पानी पेड़ घर दूध धरती आकाश किताब बगीचा गीत मछली फल",
        "credentials_otp": "कोड या पिन मत बताइए।",
        "suspicious_payment": "पैसे मत भेजिए। गिफ्ट कार्ड मत खरीदिए।",
        "remote_access": "ऐप इंस्टॉल मत कीजिए। स्क्रीन साझा मत कीजिए।",
        "secrecy": "बात छिपाने को कहें तो सावधान रहें।",
        "urgency_threat": "जल्दबाज़ी मत कीजिए। यह धोखा हो सकता है।",
        "nine": "नौ दबाइए।",
        "hang": "फ़ोन काट दीजिए।",
        "review": "सावधान। यह कॉल संदिग्ध है। कोड न बताएँ और पैसे न भेजें।",
        "clear": "कॉल की जाँच हुई है। फिर भी कोड न बताएँ और पैसे न भेजें।",
    },
    "es": {
        "greeting": "Hola, soy un asistente automático. ¿Cómo se llama y cuál es el motivo de su llamada?",
        "fallback": "Disculpe, ¿podría repetirlo?",
        "reprompt": "¿Sigue ahí? Dígame el motivo de su llamada.",
        "contain": "Lo siento, la persona con la que desea hablar no está disponible. Adiós.",
        "safe": "Para confirmar su identidad, marque la clave familiar en el teclado y luego pulse la tecla numeral.",
        "clarify": "¿De qué conoce a esa persona? ¿Podemos confirmarlo de otra manera?",
        "repeat": "Repita estas palabras en el mismo orden",
        "words": "hoja río flor aire agua árbol casa leche tierra cielo libro jardín canción pescado fruta",
        "credentials_otp": "No comparta códigos ni claves.",
        "suspicious_payment": "No envíe dinero ni compre tarjetas de regalo.",
        "remote_access": "No instale aplicaciones ni comparta su pantalla.",
        "secrecy": "Desconfíe si le piden guardar el secreto.",
        "urgency_threat": "No se apresure. Podría ser una estafa.",
        "nine": "Pulse nueve.",
        "hang": "Cuelgue.",
        "review": "Llamada sospechosa. No comparta códigos ni envíe dinero.",
        "clear": "Llamada revisada. Aun así, no comparta códigos ni envíe dinero.",
    },
}


def line(code, key, english):
    return english if code == "en" else COPY[code][key]


def challenge(code):
    words = COPY[code]["words"].split()
    return " ".join(secrets.choice(words) for _ in range(4))


def warning(category, english, *, can_exit):
    code = selected("SENIOR_LANGUAGE")
    if code == "en":
        return english
    copy = COPY[code]
    return copy[category.value] + " " + copy["nine" if can_exit else "hang"]
