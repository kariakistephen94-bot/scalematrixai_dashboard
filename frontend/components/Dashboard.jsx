"use client";

import { useEffect, useState } from "react";
import {
  CalendarClock,
  CalendarDays,
  ChevronRight,
  Layers,
  LayoutDashboard,
  Menu,
  Share2,
  Music2,
  Rocket,
  Send,
  Target,
  GraduationCap,
  NotebookPen,
  UserPlus,
  X,
  Zap,
} from "lucide-react";
import Mailboxes from "./Mailboxes";
import EmailEngine from "./EmailEngine";
import Outreach from "./Outreach";
import FollowUps from "./FollowUps";
import TikTok from "./TikTok";
import Facebook from "./Facebook";
import LinkedIn from "./LinkedIn";
import Students from "./Students";
import Training from "./Training";
import Campaigns from "./Campaigns";
import LeadsByNiche from "./LeadsByNiche";
import Overview from "./Overview";
import { Badge } from "./ui";

// Leads (Campaigns, Leads by niche), WhatsApp outreach (Outreach) and the email system (Email Engine, Mailboxes).
const navigation = [
  { name: "Overview", icon: LayoutDashboard },
  { name: "Students", icon: GraduationCap },
  { name: "Training", icon: NotebookPen },
  { name: "Campaigns", icon: Rocket },
  { name: "Leads by niche", icon: Layers },
  { name: "Outreach", icon: Send },
  { name: "Follow-ups", icon: CalendarClock },
  { name: "TikTok", icon: Music2 },
  { name: "Facebook", icon: Share2 },
  { name: "LinkedIn", icon: UserPlus },
  { name: "Email Engine", icon: Target },
  { name: "Mailboxes", icon: Send },
];

const pageDescriptions = {
  Overview: "Campaigns, messages, follow-ups and replies across WhatsApp and email.",
  Students: "Everyone registered for the free class, and a way to send the confirmation email again.",
  Training: "Publish each week's recording, lecture notes and assignment, and review what students submit.",
  Campaigns: "Pick a niche and a place. We find the businesses and message them for you.",
  "Leads by niche": "Every lead from every source, sorted by the niche it belongs to.",
  Outreach: "Paced WhatsApp messages from your accounts, and who replied.",
  TikTok: "Find local businesses on TikTok, read their contact details, and connect your own account.",
  Facebook: "Find local businesses through their public Facebook pages and read their contact details.",
  LinkedIn: "Track every connection request, message and follow-up you send by hand, and see who needs a reply.",
  "Follow-ups": "Three follow-ups for every business, in your words, and exactly when each one goes out.",
  "Email Engine": "Finds small businesses in US, UK and Canadian cities and emails them automatically.",
  Mailboxes: "Gmail and Zoho accounts your outreach emails are sent from.",
};

export default function Dashboard() {
  const [page, setPage] = useState("Overview");
  const [toast, setToast] = useState("");
  const [sidebar, setSidebar] = useState(false);

  useEffect(() => {
    // Google sends the browser back here after the Gmail sign-in (/?mail=connected&email=… or ?mail=error&reason=…).
    const params = new URLSearchParams(window.location.search);
    const tiktok = params.get("tiktok");
    if (tiktok) {
      // TikTok sends the browser back here after the login (/?tiktok=connected&name=… or ?tiktok=error&reason=…).
      setPage("TikTok");
      setToast(tiktok === "connected" ? `TikTok connected: ${params.get("name") || "your account"}` : `TikTok was not connected: ${params.get("reason") || "unknown error"}`);
      window.history.replaceState(null, "", window.location.pathname);
      return;
    }
    const result = params.get("mail");
    if (!result) return;
    setPage("Mailboxes");
    setToast(result === "connected" ? `Gmail connected: ${params.get("email")}` : `Gmail was not connected: ${params.get("reason") || "unknown error"}`);
    window.history.replaceState(null, "", window.location.pathname);
  }, []);
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(""), 5500);
    return () => clearTimeout(timer);
  }, [toast]);

  function navigate(name) {
    setPage(name);
    setSidebar(false);
  }
  const date = new Date().toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "Africa/Lagos" });

  return (
    <div className="workspace">
      <a className="skip-link" href="#workspace-main">
        Skip to workspace
      </a>
      {sidebar && <button className="sidebar-scrim" onClick={() => setSidebar(false)} aria-label="Close navigation" />}
      <aside className={`sidebar ${sidebar ? "open" : ""}`}>
        <a href="/" className="dashboard-brand">
          <img className="dashboard-logo-symbol" src="/favicon.svg" alt="ScaleMatrix AI" width="44" height="44" />
          <small>AGENCY WORKSPACE</small>
        </a>
        <div className="workspace-selector">
          <span className="workspace-avatar">SM</span>
          <span>
            <strong>ScaleMatrix AI</strong>
            <small>Personal workspace</small>
          </span>
          <Badge>LOCAL</Badge>
        </div>
        <span className="nav-caption">YOUR WORKSPACE</span>
        <nav aria-label="Main navigation">
          {navigation.map(({ name, icon: Icon }) => (
            <button
              key={name}
              className={`nav-item ${page === name ? "active" : ""}`}
              onClick={() => navigate(name)}
              aria-current={page === name ? "page" : undefined}
            >
              <Icon size={18} />
              <span>{name}</span>
              {name === "Overview" && <span className="active-nav-dot" />}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="profile">
            <span className="profile-avatar">S</span>
            <span>
              <strong>Stephen Kariaki</strong>
              <small>Agency owner</small>
            </span>
          </div>
        </div>
      </aside>
      <div className="workspace-body">
        <header className="topbar">
          <div>
            <button className="icon-button mobile-menu" onClick={() => setSidebar(true)} aria-label="Open navigation">
              <Menu size={20} />
            </button>
            <span className="breadcrumb">
              Workspace
              <ChevronRight size={13} />
              <strong>{page}</strong>
            </span>
          </div>
          <div className="topbar-right">
            <span className="private-label">
              <span />
              Private workspace
            </span>
            <span className="topbar-avatar">S</span>
          </div>
        </header>
        <main id="workspace-main" className="main-content">
          <div className="page-heading">
            <div>
              <div className="heading-kicker">SCALEMATRIX AI / {page.toUpperCase()}</div>
              <h1>{page === "Overview" ? "Your outreach at a glance." : page}</h1>
              <p>{pageDescriptions[page]}</p>
            </div>
            <span className="date-badge">
              <CalendarDays size={15} />
              {date}
            </span>
          </div>
          {page === "Overview" && <Overview onNavigate={navigate} />}
          {page === "Students" && <Students notify={setToast} />}
          {page === "Training" && <Training notify={setToast} />}
          {page === "Campaigns" && <Campaigns notify={setToast} onNavigate={navigate} />}
          {page === "Leads by niche" && <LeadsByNiche />}
          {page === "Outreach" && <Outreach notify={setToast} />}
          {page === "Follow-ups" && <FollowUps notify={setToast} />}
          {page === "TikTok" && <TikTok notify={setToast} />}
          {page === "Facebook" && <Facebook notify={setToast} />}
          {page === "LinkedIn" && <LinkedIn notify={setToast} />}
          {page === "Email Engine" && <EmailEngine notify={setToast} />}
          {page === "Mailboxes" && <Mailboxes notify={setToast} />}
          <footer className="workspace-footer">
            <span>
              <Zap size={12} />
              SCALEMATRIX AI<span>Built for your next stage.</span>
            </span>
          </footer>
        </main>
      </div>
      {toast && (
        <div className="toast" role="status">
          <span>{toast}</span>
          <button className="icon-button" aria-label="Dismiss notification" onClick={() => setToast("")}>
            <X size={15} />
          </button>
        </div>
      )}
    </div>
  );
}
