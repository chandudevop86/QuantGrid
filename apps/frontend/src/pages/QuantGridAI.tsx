import { useRef, useState } from "react";
import API from "../api/client";
type Research = {answer:string; limitations:string[]; sources:{source:string;start_line:number;end_line:number}[]; market: {latest_close:number;as_of:string;recent:boolean;pivot_support:number|null;pivot_resistance:number|null}|null; order_authorized:false};

export default function QuantGridAI() {
  const [language, setLanguage] = useState<"en" | "te">("en");
  const [question, setQuestion] = useState("");
  const [result,setResult] = useState<Research|null>(null);
  const [monitor,setMonitor] = useState<{status:string;as_of:string|null}|null>(null);
  const [monitorBusy,setMonitorBusy] = useState(false);
  const monitorLock = useRef(false);
  const chatLock = useRef(false);
  async function refreshMonitor() {
    if (monitorLock.current) return;
    monitorLock.current = true;
    setMonitorBusy(true); setMonitor(null);
    try {
      const response = await API.get("/ai/research/monitoring");
      const data = response.data;
      if (["healthy","degraded"].includes(data?.status) && typeof data.as_of === "string") {
        const age = Date.now() - Date.parse(data.as_of);
        if (age >= 0 && age <= 180000) setMonitor(data);
      }
    } catch { setMonitor(null); }
    finally { monitorLock.current = false; setMonitorBusy(false); }
  }
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState(false);
  async function ask() {
    if (chatLock.current || !question.trim()) return;
    chatLock.current = true;
    setBusy(true); setError(false); setResult(null);
    try { const response = await API.post<Research>("/ai/research/chat",{question,language},{timeout:70000});
      if(response.data.order_authorized !== false) throw new Error("Invalid research response");
      setResult(response.data);
    } catch { setError(true); } finally { chatLock.current = false; setBusy(false); }
  }
  const te = language === "te";
  return <main style={{ maxWidth: 960, margin: "auto", padding: 24 }}>
    <h1>QuantGrid AI</h1>
    <p>{te ? "పరిశోధన మాత్రమే. ఆర్డర్లు పంపదు." : "Research only. No order execution."}</p>
    <label>{te ? "భాష" : "Language"} <select disabled={busy} value={language} onChange={e => {setLanguage(e.target.value === "te" ? "te" : "en"); setResult(null); setError(false);}}>
      <option value="en">English</option><option value="te">తెలుగు</option>
    </select></label>
    <section aria-label="Research chat">
      <h2>{te ? "AI సంభాషణ" : "Research chat"}</h2>
      <label htmlFor="research-question">{te ? "మీ ప్రశ్న" : "Your question"}</label>
      <textarea id="research-question" maxLength={2000} rows={4} disabled={busy} value={question} onChange={e => {setQuestion(e.target.value);setResult(null);setError(false);}} style={{display:"block",width:"100%"}} />
      <button type="button" disabled={busy || !question.trim()} onClick={ask}>{te ? "అడగండి" : "Ask AI"}</button>
      <p role="status">{busy ? (te ? "విశ్లేషిస్తున్నాము…" : "Loading…") : error ? (te ? "AI సేవ అందుబాటులో లేదు." : "Research unavailable or access denied.") : ""}</p>
      {result && <><p style={{whiteSpace:"pre-wrap"}}>{result.answer}</p>{result.limitations.map((item,i)=><p key={i}>{item}</p>)}</>}
    </section>
    <section><h2>{te ? "మార్కెట్ విశ్లేషణ" : "Market intelligence"}</h2>{result?.market ? <p>NIFTY {result.market.latest_close} · {result.market.as_of} · {result.market.recent ? (te ? "ఇటీవలి డేటా" : "Recent") : (te ? "చారిత్రక డేటా" : "Historical")} · {te ? "మద్దతు" : "Support"} {result.market.pivot_support ?? "—"} · {te ? "నిరోధం" : "Resistance"} {result.market.pivot_resistance ?? "—"}</p> : <p>{te ? "ధృవీకరించిన డేటా అందుబాటులో లేదు." : "No verified market snapshot available."}</p>}</section>
    <section><h2>{te ? "ఆధారాలు" : "Knowledge citations"}</h2>{result?.sources.length ? <ul>{result.sources.map((s,i)=><li key={i}>{s.source}:{s.start_line}–{s.end_line}</li>)}</ul> : <p>{te ? "ఆధారాలు ఇంకా లేవు." : "No retrieved evidence."}</p>}</section>
    <section><h2>{te ? "పర్యవేక్షణ" : "Monitoring status"}</h2><button type="button" disabled={monitorBusy} onClick={refreshMonitor}>{te ? "స్థితి చూడండి" : "Refresh status"}</button><p role="status">{monitorBusy ? (te ? "తనిఖీ చేస్తున్నాము…" : "Checking…") : monitor?.status === "healthy" ? (te ? "సక్రమం" : "Healthy") : monitor?.status === "degraded" ? (te ? "సమస్య ఉంది" : "Degraded") : (te ? "స్థితి తెలియదు" : "Unknown")} {monitor?.as_of ?? ""}</p></section>
  </main>;
}
