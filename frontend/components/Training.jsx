"use client";

import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Copy,
  ExternalLink,
  ImagePlus,
  Mail,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import { Badge } from "./ui";

const when = (iso) =>
  iso
    ? new Date(iso).toLocaleString("en-GB", {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        timeZone: "Africa/Lagos",
      })
    : "";

const MAX_IMAGE = 5 * 1024 * 1024;
const MAX_VIDEOS = 6;
const MAX_QUESTIONS = 30;
// Kinds of answer a question can ask for. The names match the website's form.
const QUESTION_TYPES = [
  ["short", "Short answer"],
  ["long", "Paragraph"],
  ["choice", "Multiple choice (pick one)"],
  ["checkboxes", "Checkboxes (pick several)"],
  ["dropdown", "Dropdown"],
  ["link", "Link (screen recording, project…)"],
];
const WITH_OPTIONS = ["choice", "checkboxes", "dropdown"];

const dataUrl = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("That file could not be read."));
    reader.readAsDataURL(file);
  });

// Uploads one picture for a week and resolves to its public address.
async function uploadImage(week, file) {
  if (file.size > MAX_IMAGE)
    throw new Error(
      `${file.name || "That picture"} is larger than 5 MB. Crop or compress it, then add it again.`,
    );
  const { url } = await api("training/images", {
    method: "POST",
    body: JSON.stringify({ week, data: await dataUrl(file) }),
  });
  return url;
}

// A link as a student typed it, shortened for the table. The full address is the href.
function shortLink(link) {
  try {
    const url = new URL(link);
    const rest = url.pathname === "/" ? "" : url.pathname;
    const text = url.hostname.replace(/^www\./, "") + rest;
    return text.length > 46 ? `${text.slice(0, 45)}…` : text;
  } catch {
    return link;
  }
}

const Link = ({ href }) => (
  <a
    className="ob-link"
    href={href}
    target="_blank"
    rel="noopener noreferrer"
    title={href}
  >
    <ExternalLink size={12} /> {shortLink(href)}
  </a>
);

export default function Training({ notify }) {
  const [tab, setTab] = useState("submissions");
  return (
    <div className="ob fu">
      <div className="tabs" role="tablist">
        {[
          ["submissions", "Submissions"],
          ["weeks", "Weekly pages"],
        ].map(([value, text]) => (
          <button
            key={value}
            role="tab"
            aria-selected={tab === value}
            className={tab === value ? "active" : ""}
            onClick={() => setTab(value)}
          >
            {text}
          </button>
        ))}
      </div>
      {tab === "submissions" ? (
        <Submissions notify={notify} />
      ) : (
        <Weeks notify={notify} />
      )}
    </div>
  );
}

// ---------- what students handed in ----------
const VIEWS = [
  ["all", "All"],
  ["unreviewed", "To mark"],
  ["reviewed", "Marked"],
];

// What the student sent, in one line for the table.
function summary(s) {
  const first = s.answers.find(
    (answer) => typeof answer.value === "string" && answer.type !== "link",
  );
  const text = s.body || first?.value || "";
  if (text) return text.length > 110 ? `${text.slice(0, 110)}…` : text;
  const count = s.links.length + s.answers.length;
  return count
    ? `${count} ${count === 1 ? "answer" : "answers"}`
    : "LinkedIn post only";
}

function Submissions({ notify }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [week, setWeek] = useState("");
  const [view, setView] = useState("unreviewed");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState("");
  const limit = 25;

  const load = useCallback(async () => {
    const params = new URLSearchParams({
      view,
      limit: String(limit),
      offset: String(offset),
    });
    if (week) params.set("week", week);
    if (q.trim()) params.set("q", q.trim());
    setLoading(true);
    try {
      setData(await api(`training/submissions?${params}`));
      setError("");
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [week, view, q, offset]);

  useEffect(() => {
    const timer = setTimeout(load, q ? 300 : 0);
    return () => clearTimeout(timer);
  }, [load, q]);

  if (!data && !error)
    return <div className="panel ob-loading">Loading submissions…</div>;
  if (!data) {
    return (
      <>
        <div className="error-box">{error}</div>
        <button className="button secondary trn-start" onClick={load}>
          Try again
        </button>
      </>
    );
  }
  const pages = Math.max(1, Math.ceil(data.total / limit));

  return (
    <section className="panel ob-pad">
      {error && <div className="error-box">{error}</div>}
      <div className="fu-head">
        <div>
          <h3>Assignments and projects</h3>
          <small>
            Everything students sent from the weekly pages. Open one to read it,
            give it a score and email the score to the student. A student who
            submits again adds a new entry; the newest one is the one to mark.
          </small>
        </div>
        <button className="button secondary" onClick={load} disabled={loading}>
          <RefreshCw size={15} /> Refresh
        </button>
      </div>
      <div className="tabs ob-tabs" role="tablist">
        {VIEWS.map(([value, text]) => (
          <button
            key={value}
            role="tab"
            aria-selected={view === value}
            className={view === value ? "active" : ""}
            onClick={() => {
              setView(value);
              setOffset(0);
            }}
          >
            {text} <span>{data.counts[value]}</span>
          </button>
        ))}
      </div>
      <div className="ob-row ob-toolbar">
        <select
          aria-label="Week"
          value={week}
          onChange={(e) => {
            setWeek(e.target.value);
            setOffset(0);
          }}
        >
          <option value="">All weeks</option>
          {data.weeks.map((number) => (
            <option key={number} value={number}>
              Week {number}
            </option>
          ))}
        </select>
        <input
          placeholder="Search student, answer or link"
          aria-label="Search submissions"
          value={q}
          maxLength={80}
          onChange={(e) => {
            setQ(e.target.value);
            setOffset(0);
          }}
        />
      </div>
      {data.submissions.length === 0 ? (
        <div className="ob-empty">
          {q
            ? "No submission matches that search."
            : view === "unreviewed" && data.counts.all > 0
              ? "Nothing left to mark."
              : "No submissions yet. They appear here as soon as a student submits on a weekly page."}
        </div>
      ) : (
        <div className="table-scroll">
          <table className="ob-table fu-table">
            <thead>
              <tr>
                <th>Student</th>
                <th>Week</th>
                <th>Submitted</th>
                <th>Work</th>
                <th>Score</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {data.submissions.map((s) => (
                <Fragment key={s.id}>
                  <tr
                    className={`${s.latest ? "" : "trn-old"} ${open === s.id ? "fu-open" : ""}`}
                  >
                    <td>
                      <strong>{s.student.name || "Unknown student"}</strong>
                      <small>{s.student.email}</small>
                      <small>{s.student.phone}</small>
                    </td>
                    <td className="num">
                      Week {s.week}
                      {s.assignments > 1 && (
                        <small>
                          Assignment {s.assignment_no}
                          {s.assignment_title && `: ${s.assignment_title}`}
                        </small>
                      )}
                    </td>
                    <td>
                      {when(s.created_at)}
                      {s.attempt > 1 && <small>Submission {s.attempt}</small>}
                      {!s.latest && <small>Replaced by a newer one</small>}
                    </td>
                    <td className="trn-work">{summary(s)}</td>
                    <td>
                      {s.score == null ? (
                        s.reviewed_at ? (
                          <Badge tone="green">Reviewed</Badge>
                        ) : (
                          <Badge>Not marked</Badge>
                        )
                      ) : (
                        <>
                          <strong>
                            {s.score} / {s.max_score}
                          </strong>
                          <small>
                            {s.score_sent_at
                              ? `Emailed ${when(s.score_sent_at)}`
                              : "Not emailed"}
                          </small>
                        </>
                      )}
                    </td>
                    <td>
                      <button
                        className="button secondary"
                        onClick={() => setOpen(open === s.id ? "" : s.id)}
                      >
                        {open === s.id
                          ? "Close"
                          : s.score == null
                            ? "Open and mark"
                            : "Open"}
                      </button>
                    </td>
                  </tr>
                  {open === s.id && (
                    <tr className="fu-open">
                      <td colSpan={6}>
                        <Marking
                          submission={s}
                          notify={notify}
                          onSaved={load}
                        />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="ob-row fu-pager">
        <small>
          {data.total} {data.total === 1 ? "submission" : "submissions"}
        </small>
        <button
          className="button secondary"
          disabled={offset === 0}
          onClick={() => setOffset(Math.max(0, offset - limit))}
        >
          Previous
        </button>
        <small>
          Page {Math.floor(offset / limit) + 1} of {pages}
        </small>
        <button
          className="button secondary"
          disabled={offset + limit >= data.total}
          onClick={() => setOffset(offset + limit)}
        >
          Next
        </button>
      </div>
    </section>
  );
}

// One submission in full, with the score and feedback boxes.
function Marking({ submission: s, notify, onSaved }) {
  const [score, setScore] = useState(s.score == null ? "" : String(s.score));
  const [feedback, setFeedback] = useState(s.feedback || "");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function save(send) {
    const value = Number(score);
    if (
      score.trim() === "" ||
      Number.isNaN(value) ||
      value < 0 ||
      value > s.max_score
    )
      return setError(`Enter a score from 0 to ${s.max_score}.`);
    if (
      send &&
      !window.confirm(
        `Email ${s.student.name || "this student"} at ${s.student.email} their score of ${value} out of ${s.max_score}?`,
      )
    )
      return;
    setError("");
    setBusy(send ? "send" : "save");
    try {
      const out = await api(`training/submissions/${s.id}/mark`, {
        method: "POST",
        body: JSON.stringify({ score: value, feedback, send }),
      });
      notify?.(
        out.emailed
          ? `Score saved and emailed to ${out.email}.`
          : "Score saved. The student has not been emailed.",
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
      onSaved();
    }
  }

  async function unmark() {
    setBusy("undo");
    try {
      await api(`training/submissions/${s.id}`, {
        method: "PUT",
        body: JSON.stringify({ reviewed: !s.reviewed_at }),
      });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
      onSaved();
    }
  }

  return (
    <div className="trn-mark">
      <div className="trn-answers">
        {s.answers.map((answer) => (
          <div key={answer.id}>
            <small>{answer.label}</small>
            {answer.type === "link" ? (
              <Link href={answer.value} />
            ) : (
              <p className="ob-text">
                {Array.isArray(answer.value)
                  ? answer.value.join(", ")
                  : answer.value}
              </p>
            )}
          </div>
        ))}
        {s.body && (
          <div>
            <small>Answer or notes</small>
            <p className="ob-text">{s.body}</p>
          </div>
        )}
        {s.links.length > 0 && (
          <div>
            <small>Links</small>
            {s.links.map((link) => (
              <Link key={link} href={link} />
            ))}
          </div>
        )}
        {/* Only Assignment 1 of a week asks for the LinkedIn post. */}
        {(s.linkedin_url || s.assignment_no === 1) && (
          <div>
            <small>LinkedIn post</small>
            {s.linkedin_url ? (
              <Link href={s.linkedin_url} />
            ) : (
              <p className="ob-text">
                Not provided (sent before the LinkedIn post was required).
              </p>
            )}
          </div>
        )}
      </div>
      <div className="trn-score">
        <label className="field">
          Score out of {s.max_score}
          <input
            type="number"
            min={0}
            max={s.max_score}
            step="0.5"
            value={score}
            onChange={(e) => setScore(e.target.value)}
          />
        </label>
        <label className="field">
          Feedback for the student (optional, included in the email)
          <textarea
            rows={4}
            value={feedback}
            onChange={(e) => setFeedback(e.target.value)}
            maxLength={5000}
          />
        </label>
        {error && <div className="error-box">{error}</div>}
        <div className="ob-row">
          <button
            className="button"
            disabled={busy !== ""}
            onClick={() => save(true)}
          >
            <Mail size={14} />{" "}
            {busy === "send"
              ? "Sending…"
              : s.score_sent_at
                ? "Save and email again"
                : "Save and email score"}
          </button>
          <button
            className="button secondary"
            disabled={busy !== ""}
            onClick={() => save(false)}
          >
            {busy === "save" ? "Saving…" : "Save without emailing"}
          </button>
          {s.score == null && (
            <button
              className="text-button"
              disabled={busy !== ""}
              onClick={unmark}
            >
              {s.reviewed_at ? (
                <>
                  <Undo2 size={12} /> Move back to “To mark”
                </>
              ) : (
                "Mark as reviewed without a score"
              )}
            </button>
          )}
        </div>
        <small>
          {s.score_sent_at
            ? `Score emailed ${when(s.score_sent_at)}.`
            : "The student only sees the score once you email it."}
        </small>
      </div>
    </div>
  );
}

// ---------- the weekly pages ----------
const blank = (week) => ({
  week,
  title: "",
  videos: [{ url: "", title: "" }],
  notes: "",
  assignment: "",
  questions: [],
  max_score: 100,
  extra_assignments: [],
  published: false,
  isNew: true,
});
// Assignment 2 onwards of a week. Assignment 1 is the week's own brief, questions and score.
const blankAssignment = () => ({
  title: "",
  assignment: "",
  questions: [],
  max_score: 100,
});
const blankQuestion = () => ({
  id: "",
  type: "short",
  label: "",
  help: "",
  image: "",
  required: true,
  options: [],
});

function Weeks({ notify }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(null);

  const load = useCallback(async () => {
    try {
      setData(await api("training"));
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  if (!data && !error)
    return <div className="panel ob-loading">Loading weeks…</div>;
  if (!data) {
    return (
      <>
        <div className="error-box">{error}</div>
        <button className="button secondary trn-start" onClick={load}>
          Try again
        </button>
      </>
    );
  }

  if (editing) {
    return (
      <WeekEditor
        key={editing.week}
        initial={editing}
        taken={data.weeks.map((w) => w.week)}
        maxWeek={data.max_week}
        siteUrl={data.site_url}
        maxAssignments={data.max_assignments}
        canAddAssignments={data.more_assignments}
        migration={data.migration}
        notify={notify}
        onClose={(changed) => {
          setEditing(null);
          if (changed) load();
        }}
      />
    );
  }

  const next = Array.from({ length: data.max_week }, (_, i) => i + 1).find(
    (n) => !data.weeks.some((w) => w.week === n),
  );
  async function copy(url) {
    try {
      await navigator.clipboard.writeText(url);
      notify?.(`Copied ${url}`);
    } catch {
      notify?.(url);
    }
  }

  return (
    <section className="panel ob-pad">
      <div className="fu-head">
        <div>
          <h3>Weekly pages</h3>
          <small>
            Each week is a page on the website with the recording, your lecture
            notes and the assignment form. Publish it, then share its link in
            the group.
          </small>
        </div>
        {next && (
          <button className="button" onClick={() => setEditing(blank(next))}>
            <Plus size={15} /> Add week {next}
          </button>
        )}
      </div>
      {data.weeks.length === 0 ? (
        <div className="ob-empty">
          No weeks yet. Add Week 1 to create its page.
        </div>
      ) : (
        <div className="table-scroll">
          <table className="ob-table fu-table">
            <thead>
              <tr>
                <th>Week</th>
                <th>Status</th>
                <th>Contents</th>
                <th>Submissions</th>
                <th>Link to share</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {data.weeks
                .map((w) => ({
                  ...w,
                  extra_assignments: w.extra_assignments || [],
                }))
                .map((w) => (
                  <tr key={w.week}>
                    <td>
                      <strong>Week {w.week}</strong>
                      <small>{w.title}</small>
                    </td>
                    <td>
                      <Badge tone={w.published ? "green" : "neutral"}>
                        {w.published ? "Published" : "Draft"}
                      </Badge>
                      <small>Saved {when(w.updated_at)}</small>
                    </td>
                    <td>
                      {w.videos.length}{" "}
                      {w.videos.length === 1 ? "video" : "videos"}
                      <small>
                        {w.notes ? "Lecture notes" : "No notes yet"}
                      </small>
                      {w.extra_assignments.length > 0 && (
                        <small>
                          {w.extra_assignments.length + 1} assignments
                        </small>
                      )}
                      {[w, ...w.extra_assignments].map((a, at) => (
                        <small key={at}>
                          {w.extra_assignments.length > 0 && `${at + 1}. `}
                          {a.questions.length
                            ? `${a.questions.length} ${a.questions.length === 1 ? "question" : "questions"}, out of ${a.max_score}`
                            : `General answer box, out of ${a.max_score}`}
                        </small>
                      ))}
                    </td>
                    <td>
                      {w.submissions} from {w.students}{" "}
                      {w.students === 1 ? "student" : "students"}
                      {w.unreviewed > 0 && (
                        <small className="li-due">{w.unreviewed} to mark</small>
                      )}
                    </td>
                    <td>
                      {w.published ? (
                        <>
                          <a
                            className="ob-link"
                            href={w.url}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            <ExternalLink size={12} /> /training/week-{w.week}
                          </a>
                          <button
                            className="text-button"
                            onClick={() => copy(w.url)}
                          >
                            <Copy size={12} /> Copy link
                          </button>
                        </>
                      ) : (
                        <small>Not visible to students</small>
                      )}
                    </td>
                    <td>
                      <button
                        className="button secondary"
                        onClick={() =>
                          setEditing({
                            ...w,
                            videos: w.videos.length
                              ? w.videos
                              : [{ url: "", title: "" }],
                            questions: w.questions || [],
                            extra_assignments: w.extra_assignments || [],
                          })
                        }
                      >
                        <Pencil size={14} /> Edit
                      </button>
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// The question as the student will see it, with working controls. Nothing chosen here is saved.
function QuestionPreview({ question, index, group = 1 }) {
  const { type } = question;
  const options = question.options
    .map((option) => option.trim())
    .filter(Boolean);
  const name = `preview-${group}-${index}`;
  return (
    <div className="trn-preview">
      <small>What the student sees</small>
      <strong>
        {question.label || "Your question"}{" "}
        {!question.required && <em>Optional</em>}
      </strong>
      {question.help && <span>{question.help}</span>}
      {question.image && <img src={question.image} alt="" />}
      {type === "choice" || type === "checkboxes" ? (
        options.map((option) => (
          <label key={option}>
            <input
              type={type === "choice" ? "radio" : "checkbox"}
              name={name}
            />{" "}
            {option}
          </label>
        ))
      ) : type === "dropdown" ? (
        <select
          key={options.join("|")}
          defaultValue=""
          aria-label="Dropdown preview"
        >
          <option value="">Choose…</option>
          {options.map((option) => (
            <option key={option}>{option}</option>
          ))}
        </select>
      ) : type === "long" ? (
        <textarea
          rows={3}
          placeholder="Student writes a paragraph here"
          aria-label="Paragraph preview"
        />
      ) : (
        <input
          type={type === "link" ? "url" : "text"}
          placeholder={
            type === "link" ? "https://" : "Student writes a short answer here"
          }
          aria-label="Answer preview"
        />
      )}
    </div>
  );
}

// One question of the assignment form: its wording, an optional picture, and the kind of answer it takes.
function QuestionCard({
  question,
  index,
  count,
  week,
  group,
  onChange,
  onMove,
  onRemove,
  onError,
}) {
  const picker = useRef(null);
  const [uploading, setUploading] = useState(false);
  const choices = WITH_OPTIONS.includes(question.type);

  async function addPicture(file) {
    if (!file) return;
    setUploading(true);
    try {
      onChange({ image: await uploadImage(week, file) });
      onError("");
    } catch (e) {
      onError(e.message);
    } finally {
      setUploading(false);
    }
  }

  return (
    <div className="trn-question">
      <div className="trn-qhead">
        <strong>Question {index + 1}</strong>
        <select
          aria-label={`Question ${index + 1} answer type`}
          value={question.type}
          onChange={(e) => {
            const type = e.target.value;
            const filled = question.options.filter((option) => option.trim());
            onChange({
              type,
              options:
                WITH_OPTIONS.includes(type) && filled.length < 2
                  ? [...filled, "Option 1", "Option 2"].slice(0, 2)
                  : question.options,
            });
          }}
        >
          {QUESTION_TYPES.map(([value, text]) => (
            <option key={value} value={value}>
              {text}
            </option>
          ))}
        </select>
        <label className="trn-required">
          <input
            type="checkbox"
            checked={question.required}
            onChange={(e) => onChange({ required: e.target.checked })}
          />{" "}
          Required
        </label>
        <span className="ob-spacer" />
        <button
          type="button"
          className="icon-button"
          aria-label={`Move question ${index + 1} up`}
          disabled={index === 0}
          onClick={() => onMove(-1)}
        >
          <ArrowUp size={15} />
        </button>
        <button
          type="button"
          className="icon-button"
          aria-label={`Move question ${index + 1} down`}
          disabled={index === count - 1}
          onClick={() => onMove(1)}
        >
          <ArrowDown size={15} />
        </button>
        <button
          type="button"
          className="icon-button"
          aria-label={`Delete question ${index + 1}`}
          onClick={onRemove}
        >
          <Trash2 size={15} />
        </button>
      </div>
      <input
        aria-label={`Question ${index + 1} wording`}
        value={question.label}
        onChange={(e) => onChange({ label: e.target.value })}
        placeholder={
          question.type === "link"
            ? "Link to your screen recording"
            : "Write the question"
        }
        maxLength={300}
      />
      <input
        aria-label={`Question ${index + 1} hint`}
        value={question.help}
        onChange={(e) => onChange({ help: e.target.value })}
        placeholder="Hint shown under the question (optional)"
        maxLength={500}
      />
      {choices && (
        <div className="trn-options">
          {question.options.map((option, at) => (
            <div className="trn-option" key={at}>
              {question.type === "dropdown" ? (
                <span className="trn-optionno">{at + 1}.</span>
              ) : (
                <input
                  type={question.type === "choice" ? "radio" : "checkbox"}
                  disabled
                  aria-hidden="true"
                />
              )}
              <input
                aria-label={`Question ${index + 1} option ${at + 1}`}
                value={option}
                autoFocus={
                  option === "" && at === question.options.length - 1 && at > 1
                }
                onChange={(e) =>
                  onChange({
                    options: question.options.map((item, i) =>
                      i === at ? e.target.value : item,
                    ),
                  })
                }
                onKeyDown={(e) => {
                  if (e.key !== "Enter") return;
                  e.preventDefault();
                  onChange({ options: [...question.options, ""] });
                }}
                placeholder={`Option ${at + 1}`}
                maxLength={200}
              />
              <button
                type="button"
                className="icon-button"
                aria-label={`Delete option ${at + 1} of question ${index + 1}`}
                disabled={question.options.length <= 2}
                onClick={() =>
                  onChange({
                    options: question.options.filter((_, i) => i !== at),
                  })
                }
              >
                <X size={14} />
              </button>
            </div>
          ))}
          {question.options.length < 20 && (
            <button
              type="button"
              className="text-button"
              onClick={() => onChange({ options: [...question.options, ""] })}
            >
              <Plus size={12} /> Add option
            </button>
          )}
        </div>
      )}
      <QuestionPreview question={question} index={index} group={group} />
      <div className="ob-row">
        {question.image ? (
          <>
            <img
              className="trn-qimage"
              src={question.image}
              alt={`Picture for question ${index + 1}`}
            />
            <button
              type="button"
              className="text-button"
              onClick={() => onChange({ image: "" })}
            >
              <Trash2 size={12} /> Remove picture
            </button>
          </>
        ) : (
          <button
            type="button"
            className="text-button"
            disabled={uploading}
            onClick={() => picker.current.click()}
          >
            <ImagePlus size={12} />{" "}
            {uploading
              ? "Uploading picture…"
              : "Add a picture to this question"}
          </button>
        )}
        <input
          ref={picker}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif"
          hidden
          onChange={(e) => {
            addPicture(e.target.files[0]);
            e.target.value = "";
          }}
        />
      </div>
    </div>
  );
}

// One assignment of a week: its brief, the questions on its form and what it is marked out of.
// `value` is the week itself for Assignment 1, or one of its extra assignments.
function AssignmentFields({
  number,
  several,
  value,
  week,
  onChange,
  onRemove,
  onError,
}) {
  const questions = value.questions || [];
  const setQuestion = (index, patch) =>
    onChange({
      questions: questions.map((question, i) =>
        i === index ? { ...question, ...patch } : question,
      ),
    });
  function moveQuestion(index, by) {
    const moved = [...questions];
    [moved[index], moved[index + by]] = [moved[index + by], moved[index]];
    onChange({ questions: moved });
  }
  const name = several ? `Assignment ${number}` : "Assignment or project";

  return (
    <fieldset className="trn-group">
      <legend>{name}</legend>
      {number > 1 && (
        <div className="trn-assignhead">
          <input
            aria-label={`Assignment ${number} name`}
            value={value.title}
            onChange={(e) => onChange({ title: e.target.value })}
            placeholder={`Name shown to students, for example “Build a lead bot” (optional)`}
            maxLength={120}
          />
          {onRemove && (
            <button type="button" className="text-button" onClick={onRemove}>
              <Trash2 size={12} /> Remove assignment {number}
            </button>
          )}
        </div>
      )}
      <small>
        The brief students read above the form. Markdown works here too.
      </small>
      <textarea
        aria-label={`${name} brief`}
        rows={6}
        value={value.assignment}
        onChange={(e) => onChange({ assignment: e.target.value })}
        maxLength={20000}
        placeholder={
          "Build an AI research assistant, then answer the questions below."
        }
      />
      <strong className="trn-sub">Questions on the form</strong>
      <small>
        Build the form students fill in. Each question takes one kind of answer,
        can be required or optional, and can carry a picture. With no questions,
        students get a general answer box and link fields instead.{" "}
        {number === 1
          ? "The form also asks for the link to their LinkedIn post about the week; you do not need to add that."
          : "Only Assignment 1 asks for the LinkedIn post, so it is not repeated here."}
      </small>
      {questions.map((question, index) => (
        <QuestionCard
          key={index}
          question={question}
          index={index}
          count={questions.length}
          week={week}
          group={number}
          onChange={(patch) => setQuestion(index, patch)}
          onMove={(by) => moveQuestion(index, by)}
          onRemove={() =>
            onChange({ questions: questions.filter((_, i) => i !== index) })
          }
          onError={onError}
        />
      ))}
      {questions.length < MAX_QUESTIONS && (
        <button
          type="button"
          className="button secondary trn-start"
          onClick={() =>
            onChange({ questions: [...questions, blankQuestion()] })
          }
        >
          <Plus size={15} /> Add question
        </button>
      )}
      <label className="trn-outof">
        Marked out of
        <input
          type="number"
          min={1}
          max={1000}
          value={value.max_score}
          onChange={(e) => onChange({ max_score: e.target.value })}
        />
      </label>
    </fieldset>
  );
}

function WeekEditor({
  initial,
  taken,
  maxWeek,
  siteUrl,
  maxAssignments = 6,
  canAddAssignments = true,
  migration,
  notify,
  onClose,
}) {
  const [form, setForm] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(0);
  const [error, setError] = useState("");
  const [dirty, setDirty] = useState(false);
  const notes = useRef(null);
  const picker = useRef(null);
  // Where the next screenshot goes when the notes box is not focused: the end of the notes.
  const cursor = useRef(null);

  const set = (patch) => {
    setForm((current) => ({ ...current, ...patch }));
    setDirty(true);
  };
  const setVideo = (index, patch) =>
    set({
      videos: form.videos.map((video, i) =>
        i === index ? { ...video, ...patch } : video,
      ),
    });
  const extras = form.extra_assignments || [];
  const setExtra = (index, patch) =>
    set({
      extra_assignments: extras.map((extra, i) =>
        i === index ? { ...extra, ...patch } : extra,
      ),
    });
  // Assignments are numbered by their place, so only the last one can go without renumbering what students already sent.
  function removeLastExtra() {
    const last = extras[extras.length - 1];
    const filled =
      last.title.trim() || last.assignment.trim() || last.questions.length;
    if (
      !filled ||
      window.confirm(
        `Remove Assignment ${extras.length + 1} from Week ${form.week}? Its brief and questions are deleted when you save. Work students already sent for it stays in Submissions.`,
      )
    )
      set({ extra_assignments: extras.slice(0, -1) });
  }

  async function addImages(files, at) {
    const images = [...files].filter((file) => file.type.startsWith("image/"));
    if (!images.length) return;
    let position = at ?? cursor.current;
    for (const file of images) {
      setUploading((count) => count + 1);
      try {
        const url = await uploadImage(form.week, file);
        const snippet = `\n\n![Screenshot](${url})\n\n`;
        const start = position;
        setForm((current) => {
          const index =
            start == null
              ? current.notes.length
              : Math.min(start, current.notes.length);
          return {
            ...current,
            notes:
              current.notes.slice(0, index) +
              snippet +
              current.notes.slice(index),
          };
        });
        if (position != null) position += snippet.length;
        setDirty(true);
        setError("");
      } catch (e) {
        setError(e.message);
      } finally {
        setUploading((count) => count - 1);
      }
    }
    cursor.current = position;
  }

  function pasted(event) {
    const files = [...event.clipboardData.files].filter((file) =>
      file.type.startsWith("image/"),
    );
    if (!files.length) return;
    event.preventDefault();
    addImages(files, event.target.selectionStart);
  }

  async function save(event) {
    event.preventDefault();
    setSaving(true);
    try {
      const saved = await api(`training/weeks/${form.week}`, {
        method: "PUT",
        body: JSON.stringify({
          title: form.title,
          videos: form.videos,
          notes: form.notes,
          assignment: form.assignment,
          questions: form.questions,
          max_score: Number(form.max_score) || 100,
          extra_assignments: extras.map((extra) => ({
            ...extra,
            max_score: Number(extra.max_score) || 100,
          })),
          published: form.published,
        }),
      });
      notify?.(
        saved.published
          ? `Week ${saved.week} is live at ${saved.url}`
          : `Week ${saved.week} saved as a draft. Students cannot see it yet.`,
      );
      onClose(true);
    } catch (e) {
      setError(e.message);
      setSaving(false);
    }
  }

  function close() {
    if (
      !dirty ||
      window.confirm("Leave without saving your changes to this week?")
    )
      onClose(false);
  }

  return (
    <form className="panel ob-pad trn-editor" onSubmit={save}>
      <div className="fu-head">
        <div>
          <h3>{initial.isNew ? "New week" : `Week ${form.week}`}</h3>
          <small>
            Page address: {siteUrl}/training/week-{form.week}
          </small>
        </div>
        <button type="button" className="button secondary" onClick={close}>
          Back to all weeks
        </button>
      </div>

      <div className="trn-top">
        <label className="field">
          Week
          <select
            value={form.week}
            disabled={!initial.isNew}
            onChange={(e) => set({ week: Number(e.target.value) })}
          >
            {Array.from({ length: maxWeek }, (_, i) => i + 1)
              .filter((n) => n === initial.week || !taken.includes(n))
              .map((n) => (
                <option key={n} value={n}>
                  Week {n}
                </option>
              ))}
          </select>
        </label>
        <label className="field">
          Title
          <input
            value={form.title}
            onChange={(e) => set({ title: e.target.value })}
            placeholder="AI Fundamentals"
            maxLength={200}
            required
          />
        </label>
      </div>

      <fieldset className="trn-group">
        <legend>Recording</legend>
        <small>
          Paste the YouTube link. If the week is split into parts, add one row
          for each and they appear in this order.
        </small>
        {form.videos.map((video, index) => (
          <div className="trn-video" key={index}>
            <input
              aria-label={`Video ${index + 1} link`}
              value={video.url}
              onChange={(e) => setVideo(index, { url: e.target.value })}
              placeholder="https://youtu.be/…"
              maxLength={300}
            />
            <input
              aria-label={`Video ${index + 1} label`}
              value={video.title}
              onChange={(e) => setVideo(index, { title: e.target.value })}
              placeholder={
                form.videos.length > 1
                  ? `Part ${index + 1} (optional label)`
                  : "Label (optional)"
              }
              maxLength={120}
            />
            <button
              type="button"
              className="icon-button"
              aria-label={`Remove video ${index + 1}`}
              onClick={() =>
                set({
                  videos:
                    form.videos.length > 1
                      ? form.videos.filter((_, i) => i !== index)
                      : [{ url: "", title: "" }],
                })
              }
            >
              <Trash2 size={15} />
            </button>
          </div>
        ))}
        {form.videos.length < MAX_VIDEOS && (
          <button
            type="button"
            className="text-button"
            onClick={() =>
              set({ videos: [...form.videos, { url: "", title: "" }] })
            }
          >
            <Plus size={12} /> Add another video
          </button>
        )}
      </fieldset>

      <fieldset className="trn-group">
        <legend>Lecture notes</legend>
        <small>
          Write in Markdown: # for a heading, - for a list, **bold**, and ```
          around code. To add a screenshot, paste it straight into the notes
          (Cmd+V) or use the button. It is uploaded and placed where your cursor
          is.
        </small>
        <textarea
          ref={notes}
          className="trn-notes"
          aria-label="Lecture notes"
          rows={18}
          value={form.notes}
          onChange={(e) => set({ notes: e.target.value })}
          onBlur={(e) => (cursor.current = e.target.selectionStart)}
          onPaste={pasted}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            if (!e.dataTransfer.files.length) return;
            e.preventDefault();
            addImages(e.dataTransfer.files, e.target.selectionStart);
          }}
          maxLength={100000}
          placeholder={
            "## What we covered\n\n- First point\n- Second point\n\nPaste a screenshot here."
          }
        />
        <div className="ob-row">
          <button
            type="button"
            className="button secondary"
            disabled={uploading > 0}
            onClick={() => picker.current.click()}
          >
            <ImagePlus size={15} />{" "}
            {uploading > 0 ? "Uploading screenshot…" : "Add screenshot"}
          </button>
          <input
            ref={picker}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            multiple
            hidden
            onChange={(e) => {
              addImages(e.target.files);
              e.target.value = "";
            }}
          />
          <small>PNG, JPEG, WebP or GIF, up to 5 MB each.</small>
        </div>
      </fieldset>

      <AssignmentFields
        number={1}
        several={extras.length > 0}
        value={form}
        week={form.week}
        onChange={set}
        onError={setError}
      />
      {extras.map((extra, index) => (
        <AssignmentFields
          key={index}
          number={index + 2}
          several
          value={extra}
          week={form.week}
          onChange={(patch) => setExtra(index, patch)}
          onRemove={index === extras.length - 1 ? removeLastExtra : null}
          onError={setError}
        />
      ))}
      {!canAddAssignments ? (
        <small className="trn-more">
          To give a week more than one assignment, run {migration} from the
          website project once in the Supabase SQL Editor, then reload this
          page.
        </small>
      ) : (
        extras.length + 1 < maxAssignments && (
          <div className="trn-more">
            <button
              type="button"
              className="button secondary"
              onClick={() =>
                set({ extra_assignments: [...extras, blankAssignment()] })
              }
            >
              <Plus size={15} /> Add assignment {extras.length + 2} to Week{" "}
              {form.week}
            </button>
            <small>
              Each assignment gets its own form on the week page, is submitted
              on its own and has its own score.
            </small>
          </div>
        )
      )}

      <label className="trn-publish">
        <input
          type="checkbox"
          checked={form.published}
          onChange={(e) => set({ published: e.target.checked })}
        />
        <span>
          <strong>Published</strong>
          <small>
            {form.published
              ? "Anyone with the link can open this week and registered students can submit."
              : "Draft. The page tells students this week is not out yet, and submissions are closed."}
          </small>
        </span>
      </label>

      {error && <div className="error-box">{error}</div>}
      <div className="ob-row">
        <button
          className="button"
          type="submit"
          disabled={saving || uploading > 0}
        >
          {saving
            ? "Saving…"
            : form.published
              ? "Save and publish"
              : "Save draft"}
        </button>
        <button type="button" className="button secondary" onClick={close}>
          Cancel
        </button>
      </div>
    </form>
  );
}
