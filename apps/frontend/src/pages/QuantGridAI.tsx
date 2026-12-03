import { useState } from "react";
import API from "../api/client";
type Research = {answer:string; limitations:string[]; sources:{source:string;start_line:number;end_line:number}[]; market: {latest_close:number;as_of:string;recent:boolean;pivot_support:number|null;pivot_resistance:number|null}|null; order_authorized:false};

export default function QuantGridAI() {
  const [language, setLanguage] = useState<"en" | "te">("en");
  const [question, setQuestion] = useState("");
  const [result,setResult] = useState<Research|null>(null);
  const [monitor,setMonitor] = useState<{status:string;as_of:string|null}|null>(null);
  async function refreshMonitor() {
    setMonitor(null);
    try { const response = await API.get("/ai/research/monitoring"); setMonitor(response.data); } catch { setMonitor(null); }
  }
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState(false);
  async function ask() {
    setBusy(true); setError(false); setResult(null);
    try { const response = await API.post<Research>("/ai/research/chat",{question,language},{timeout:70000});
      if(response.data.order_authorized !== false) throw new Error("Invalid research response");
      setResult(response.data);
    } catch { setError(true); } finally { setBusy(false); }
  }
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
      <button type="button" disabled={busy || !question.trim()} onClick={ask}>{te ? "అడగండి" : "Ask AI"}</button>
      <p role="status">{busy ? "Loading…" : error ? (te ? "AI సేవ అందుబాటులో లేదు." : "Research unavailable or access denied.") : ""}</p>
      {result && <><p style={{whiteSpace:"pre-wrap"}}>{result.answer}</p>{result.limitations.map((item,i)=><p key={i}>{item}</p>)}</>}
    </section>
    <section><h2>{te ? "మార్కెట్ విశ్లేషణ" : "Market intelligence"}</h2>{result?.market ? <p>NIFTY {result.market.latest_close} · {result.market.as_of} · {result.market.recent ? "Recent" : "Historical"} · Support {result.market.pivot_support ?? "—"} · Resistance {result.market.pivot_resistance ?? "—"}</p> : <p>{te ? "ధృవీకరించిన డేటా అందుబాటులో లేదు." : "No verified market snapshot available."}</p>}</section>
    <section><h2>{te ? "ఆధారాలు" : "Knowledge citations"}</h2>{result?.sources.length ? <ul>{result.sources.map((s,i)=><li key={i}>{s.source}:{s.start_line}–{s.end_line}</li>)}</ul> : <p>{te ? "ఆధారాలు ఇంకా లేవు." : "No retrieved evidence."}</p>}</section>
    <section><h2>{te ? "పర్యవేక్షణ" : "Monitoring status"}</h2><button type="button" onClick={refreshMonitor}>{te ? "స్థితి చూడండి" : "Refresh status"}</button><p>{monitor?.status ?? "Unknown"} {monitor?.as_of ?? ""}</p></section>
  </main>;
}
