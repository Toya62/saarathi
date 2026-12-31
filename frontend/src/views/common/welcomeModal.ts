import "./welcomeModal.css";
import { openUpgradeModal } from "./upgradeModal";
import { openExtensionInstallModal } from "./extensionInstallModal";
import { escapeHtml } from "../../utils";
export interface UserSession{id:number;email:string;full_name:string;role:string;tier:string}
export const WELCOME_VERSION="v2";
export const welcomeKey=(id:number)=>`kjc_welcomed_${WELCOME_VERSION}_${id}`;
export function shouldShowWelcome(id:number):boolean{
  if(localStorage.getItem(welcomeKey(id)))return false;
  if(localStorage.getItem(`kjc_welcomed_${id}`)){localStorage.setItem(welcomeKey(id),"true");return false;}
  return true;
}
let lastFocus:HTMLElement|null=null;let keyHandler:((e:KeyboardEvent)=>void)|null=null;
export function closeWelcomeModal():void{
  document.querySelector("#kjc-welcome-modal-overlay")?.remove();
  if(keyHandler)document.removeEventListener("keydown",keyHandler,true);keyHandler=null;
  document.body.style.removeProperty("overflow");lastFocus?.focus?.();lastFocus=null;
}
export function openWelcomeModal(user:UserSession):void{
  closeWelcomeModal();lastFocus=document.activeElement as HTMLElement;
  const overlay=document.createElement("div");overlay.id="kjc-welcome-modal-overlay";overlay.className="kjc-welcome-overlay";
  const name=escapeHtml(user.full_name||user.email.split("@")[0]||"Candidate");
  const isPro=user.role==="admin"||user.tier==="pro"||user.id===1;
  overlay.innerHTML=`<div id="kjc-welcome-modal" class="kjc-welcome-modal" role="dialog" aria-modal="true" aria-labelledby="kjc-welcome-title">
  <header class="kjc-welcome-head"><div><h2 id="kjc-welcome-title">Welcome to Saarathi</h2><p>Hi <strong>${name}</strong>, your job search and application engine is ready.</p></div>
  <button id="kjc-welcome-close" class="kjc-welcome-close" type="button" aria-label="Close welcome">&times;</button></header>
  <div class="kjc-welcome-body">
    <div class="kjc-welcome-grid">
      <section class="kjc-welcome-card"><h3>Portal Scraper</h3><p>Job ingestion across LinkedIn, Indeed and top job boards.</p></section>
      <section class="kjc-welcome-card"><h3>AI Match Engine</h3><p>AI scoring mapped to your verified profile.</p></section>
      <section class="kjc-welcome-card"><h3>ATS Tailoring</h3><p>Tailored German and English PDF applications.</p></section>
    </div>
    <section class="kjc-welcome-banner"><div><h3>Saarathi ATS Auto-Fill Extension</h3><p>Fill forms and attach PDFs on Workday, Lever and Personio.</p></div>
    <button id="kjc-welcome-btn-ext" class="kjc-welcome-btn" type="button">Install Guide</button></section>
    <section class="kjc-welcome-plan"><div><h3><span class="kjc-welcome-dot"></span>${isPro?"PRO Tier Active":"FREE Tier Active"}</h3><p>${isPro?"All portals and full quotas":"1 run/day, 25 AI matches/mo"}</p></div>
    ${isPro?"":`<button id="kjc-welcome-btn-pro" class="kjc-welcome-btn" type="button">Unlock PRO Tier</button>`}</section>
  </div>
  <footer class="kjc-welcome-foot"><button id="kjc-welcome-btn-skip" class="kjc-welcome-btn" type="button">Skip</button>
  <button id="kjc-welcome-btn-start" class="kjc-welcome-btn kjc-welcome-btn-primary" type="button">Get Started</button></footer></div>`;
  document.body.appendChild(overlay);document.body.style.overflow="hidden";
  const finish=()=>{localStorage.setItem(welcomeKey(user.id),"true");closeWelcomeModal();};
  overlay.querySelector("#kjc-welcome-close")?.addEventListener("click",finish);
  overlay.querySelector("#kjc-welcome-btn-skip")?.addEventListener("click",finish);
  overlay.querySelector("#kjc-welcome-btn-start")?.addEventListener("click",finish);
  overlay.querySelector("#kjc-welcome-btn-ext")?.addEventListener("click",()=>{finish();openExtensionInstallModal();});
  overlay.querySelector("#kjc-welcome-btn-pro")?.addEventListener("click",()=>{finish();openUpgradeModal();});
  overlay.addEventListener("click",e=>{if(e.target===overlay)finish();});
  keyHandler=(e:KeyboardEvent)=>{
    if(e.key==="Escape"){e.preventDefault();finish();return;}
    if(e.key!=="Tab")return;
    const f=[...overlay.querySelectorAll<HTMLElement>("button:not([disabled])")];if(!f.length)return;
    const first=f[0],last=f[f.length-1];
    if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus();}
    else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}
  };
  document.addEventListener("keydown",keyHandler,true);
  overlay.querySelector<HTMLButtonElement>("#kjc-welcome-close")?.focus();
}
