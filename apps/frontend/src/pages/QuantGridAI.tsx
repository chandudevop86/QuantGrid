import { useState } from "react";

export default function QuantGridAI() {
  const [language, setLanguage] = useState<"en" | "te">("en");
  const [question, setQuestion] = useState("");
  const te = language === "te";
  return <main style={{ maxWidth: 960, margin: "auto", padding: 24 }}>
    <h1>QuantGrid AI</h1>
    <p>{te ? "పరిశోధన మాత్రమే. ఆర్డర్లు పంపదు." : "Research only. No order execution."}</p>
    <label>{te ? "భాష" : "Language"} <select value={language} onChange={e => setLanguage(e.target.value === "te" ? "te" : "en")}>
      <option value="en">English</option><option value="te">తెలుగు</option>
    </select></label>
    <section aria-label="Research chat">
      <h2>{te ? "AI సంభాషణ" : "Research chat"}</h2>
      <label htmlFor="research-question">{te ? "మీ ప్రశ్న" : "Your question"}</label>
      <textarea id="research-question" maxLength={2000} rows={4} value={question} onChange={e => setQuestion(e.target.value)} style={{display:"block",width:"100%"}} />
      <button disabled>{te ? "అడగండి" : "Ask AI"}</button>
      <p role="status">{te ? "AI సేవ ఇంకా అనుసంధానం కాలేదు." : "AI service not connected. Questions are not transmitted."}</p>
    </section>
    <section><h2>{te ? "మార్కెట్ విశ్లేషణ" : "Market intelligence"}</h2><p>{te ? "ధృవీకరించిన డేటా అందుబాటులో లేదు." : "No verified market snapshot available."}</p></section>
    <section><h2>{te ? "ఆధారాలు" : "Knowledge citations"}</h2><p>{te ? "ఆధారాలు ఇంకా లేవు." : "No retrieved evidence."}</p></section>
    <section><h2>{te ? "పర్యవేక్షణ" : "Monitoring status"}</h2><p>{te ? "స్థితి తెలియదు." : "Status unknown — watchdog feed not connected."}</p></section>
  </main>;
}
