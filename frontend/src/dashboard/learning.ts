/**
 * The Learning view: what JARVIS has learned, what is waiting for the user,
 * and the two buttons that are the user's whole say over it — approve and
 * retire.
 *
 * Lesson titles and bodies were written by a local model out of failed runs'
 * output, and a run's output is text a stranger can influence. Same
 * discipline as Sessions and Memory: textContent only, never innerHTML. A
 * lesson the server flags as reading like an instruction is marked as such
 * and asks for a confirmation before it is approved, because approving it is
 * what puts it in front of unattended runs.
 *
 * No socket backs this: lessons change when a run finishes or the local
 * model has reflected, neither of which the dashboard hears about. It polls,
 * and re-fetches when the tab is opened and after every action.
 */
import {
  getLearning, approveLearning, retireLearning, approvePaperExperiment, setPaperHalt, ApiError,
  type LearningSnapshot, type LearnedLesson, type LearnedSkill,
} from "./api";
import { el, row, button, pill, emptyState, kv } from "./ui";

const POLL_MS = 30_000;

let started = false;
let acting = false;

function byId(id: string): HTMLElement | null {
  return document.getElementById(id);
}

function setMeta(id: string, count: number): void {
  const meta = byId(id);
  if (meta) meta.textContent = count > 0 ? String(count) : "";
}

function setBadge(count: number): void {
  const badge = byId("learning-tab-badge");
  if (!badge) return;
  badge.textContent = String(count);
  badge.hidden = count === 0;
}

function showBanner(text: string | null): void {
  const banner = byId("learning-banner");
  if (!banner) return;
  banner.hidden = text === null;
  banner.textContent = text ?? "";
}

/** The sentence the server answered with: the outcome of the last action. */
function say(text: string): void {
  const said = byId("learning-said");
  if (!said) return;
  said.hidden = text === "";
  said.textContent = text;
}

function setUnavailable(unavailable: boolean): void {
  const notice = byId("learning-unavailable");
  const body = byId("learning-body");
  if (notice) notice.hidden = !unavailable;
  if (body) body.hidden = unavailable;
}

async function act(action: "approve" | "retire", ref: string): Promise<void> {
  if (acting) return;
  acting = true;
  try {
    say(await (action === "approve" ? approveLearning(ref) : retireLearning(ref)));
  } catch (e) {
    console.error(`[learning] ${action} failed`, e);
    say(`Could not ${action} that — the server did not accept it.`);
  } finally {
    acting = false;
  }
  await reconcile();
}

function approveLesson(lesson: LearnedLesson): void {
  if (lesson.risky && !window.confirm(
    `Lesson ${lesson.id} reads like an instruction rather than advice:\n\n` +
    `${lesson.title}\n${lesson.body}\n\nApprove it anyway?`)) {
    return;
  }
  void act("approve", `lesson ${lesson.id}`);
}

function scopeLabel(scope: LearnedLesson["scope"]): string {
  if (scope === "brain") return "how JARVIS works";
  if (scope === "trading") return "the bots' trading";
  return "advice for runs";
}

function lessonRow(lesson: LearnedLesson, waiting: boolean): HTMLElement {
  const r = row({ tone: lesson.risky ? "bad" : waiting ? "accent" : undefined });
  r.setTitle(lesson.title);
  r.setSub(lesson.body);
  const merged = lesson.parents.length > 0
    ? ` · merges ${lesson.parents.map((p) => `#${p}`).join(", ")}` : "";
  r.setNote(`#${lesson.id} · ${scopeLabel(lesson.scope)} · from ${lesson.source}${merged}`);
  if (lesson.risky) r.addTrail(pill("reads like an instruction", "bad"));
  if (!waiting) {
    const uses = lesson.uses === 1 ? "1 use" : `${lesson.uses} uses`;
    const record = lesson.scope === "runs"
      ? `${Math.round(lesson.reliability * 100)}% over ${uses}`
      : lesson.scope === "trading" ? "from the record" : "in every conversation";
    r.addMeta(record, { cls: "learning-row-record" });
  }
  if (waiting) {
    r.addTrail(button("Approve", () => approveLesson(lesson), { tone: "ok" }));
  }
  r.addTrail(button(waiting ? "Reject" : "Retire",
    () => void act("retire", `lesson ${lesson.id}`), { quiet: true }));
  return r.root;
}

/** `waitingList` is the "Waiting For You" copy of a skill, which is the only
 * one that offers Approve: a skill whose v1 is in use and whose v2 waits
 * appears in both lists, and one button for one decision is enough. */
function skillRow(skill: LearnedSkill, waitingList: boolean): HTMLElement {
  const waiting = skill.status === "candidate";
  const green = skill.total > 0 && skill.passed === skill.total;
  const r = row({ tone: waiting ? "accent" : skill.status === "retired" ? "dim" : undefined,
                  dim: skill.status === "retired" });
  r.setTitle(skill.name);
  r.setSub(skill.description);
  const inUse = skill.active_version !== null ? `v${skill.active_version} in use` : "not in use";
  r.setNote(`${inUse} · latest v${skill.version} · ${skill.note}`);
  r.addMeta(`${skill.passed}/${skill.total} tests`, { cls: "learning-row-record" });
  if (skill.calls > 0) {
    r.addMeta(`${skill.calls - skill.call_failures}/${skill.calls} calls ok`,
              { cls: "learning-row-record" });
  }
  if (waitingList && waiting && green) {
    r.addTrail(button(`Approve v${skill.version}`,
      () => void act("approve", skill.name), { tone: "ok" }));
  }
  if (skill.active_version !== null || waiting) {
    r.addTrail(button("Retire", () => void act("retire", `skill ${skill.name}`),
                      { quiet: true }));
  }
  return r.root;
}

function paintState(snap: LearningSnapshot): void {
  const holder = byId("learning-state");
  if (!holder) return;
  const llm = snap.local_llm;
  const facts = kv();
  facts.add("Local model", llm.enabled ? `${llm.model} at ${llm.url}` :
    "not configured — set JARVIS_LOCAL_LLM_MODEL", llm.enabled ? "ok" : "warn");
  facts.add("Auto-apply", snap.auto_apply
    ? "on — run lessons go on trial without approval"
    : "off — nothing is used until you approve it");
  facts.add("Lessons", `${snap.lessons.active} in use · ${snap.lessons.candidate} waiting · ` +
                       `${snap.lessons.retired} retired`);
  const failures = snap.experiences.failure ?? 0;
  const pending = snap.experiences.pending_reviews ?? snap.experiences.unreflected_failures ?? 0;
  facts.add("Experiences", `${snap.experiences.success ?? 0} succeeded · ${failures} failed` +
                           (pending ? ` · ${pending} not yet reflected on` : ""),
            pending && !llm.enabled ? "warn" : undefined);
  const review = snap.review;
  if (review) {
    const retry = review.next_attempt_at
      ? Math.max(0, Math.ceil(review.next_attempt_at - Date.now() / 1000)) : 0;
    const message = review.state === "reviewing" ? "Reviewing experiences in the background"
      : review.state === "retrying" ? `Review delayed; retrying automatically in ${retry}s`
      : review.state === "disabled" ? "Waiting for a configured review model"
      : review.automatic ? "Watching for completed work; checks pending experiences every 30s"
      : "Starts automatically with Jarvis";
    facts.add("Automatic review", message,
      review.state === "retrying" || review.state === "disabled" ? "warn" : "ok");
    if (review.last_completed_at) {
      facts.add("Last review", new Date(review.last_completed_at * 1000).toLocaleString());
    }
    if (review.last_error) facts.add("Review issue", review.last_error, "warn");
  }
  const empire = snap.empire;
  if (empire?.configured) {
    const last = empire.last_study;
    facts.add("MegaEmpire", last
      ? `${empire.trades_studied} trades studied · ${last.findings} finding(s) · read-only`
      : "connected, not studied yet · read-only");
  }
  if (snap.busy.length) facts.add("Working on", snap.busy.join(", "), "accent");
  holder.replaceChildren(facts.root);
}

function paintPending(snap: LearningSnapshot): void {
  const list = byId("learning-pending-list");
  if (!list) return;
  list.replaceChildren();
  const waitingSkills = snap.skills.filter((s) => s.status === "candidate");
  const count = snap.lessons.candidate + waitingSkills.length;
  setMeta("learning-pending-meta", count);
  setBadge(count);
  if (snap.pending.length === 0 && waitingSkills.length === 0) {
    list.append(emptyState("Nothing waiting for you.", true));
    return;
  }
  if (snap.pending.length > 1) {
    const all = el("div", "learning-bulk");
    all.append(
      button("Approve all", () => void act("approve", "all pending"), { tone: "ok" }),
      el("span", "learning-hint",
         "Lessons that read like instructions are held back; approve those one by one."));
    list.append(all);
  }
  for (const lesson of snap.pending) list.append(lessonRow(lesson, true));
  for (const skill of waitingSkills) list.append(skillRow(skill, true));
}

function paintActive(lessons: LearnedLesson[]): void {
  const list = byId("learning-active-list");
  if (!list) return;
  list.replaceChildren();
  setMeta("learning-active-meta", lessons.length);
  if (lessons.length === 0) {
    list.append(emptyState("No lessons in use yet.", true));
    return;
  }
  for (const lesson of lessons) list.append(lessonRow(lesson, false));
}

function paintSkills(skills: LearnedSkill[]): void {
  const list = byId("learning-skills-list");
  if (!list) return;
  list.replaceChildren();
  // Everything but a brand-new skill nobody has approved yet: that one lives
  // only under "Waiting For You".
  const shown = skills.filter((s) => s.active_version !== null || s.status !== "candidate");
  setMeta("learning-skills-meta", shown.length);
  if (shown.length === 0) {
    list.append(emptyState("No skills in use. Ask JARVIS to learn one.", true));
    return;
  }
  for (const skill of shown) list.append(skillRow(skill, false));
}

function paintActivity(lines: string[]): void {
  const list = byId("learning-activity-list");
  if (!list) return;
  list.replaceChildren();
  if (lines.length === 0) {
    list.append(emptyState("Nothing since the server started.", true));
    return;
  }
  for (const line of lines) list.append(el("div", "learning-activity", line));
}

async function reconcile(): Promise<void> {
  let snap: LearningSnapshot;
  try {
    snap = await getLearning();
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      setUnavailable(true);
      showBanner(null);
      return;
    }
    console.error("[learning] reconcile failed", e);
    showBanner("Cannot reach the JARVIS server.");
    return;
  }
  setUnavailable(false);
  showBanner(null);
  paintState(snap);
  paintStudies(snap);
  paintResearch(snap);
  paintTrading(snap);
  paintPending(snap);
  paintActive(snap.active);
  paintSkills(snap.skills);
  paintActivity(snap.activity);
}

export function initLearning(): void {
  if (started) return;
  started = true;
  void reconcile();
  setInterval(() => void reconcile(), POLL_MS);
}

export function refreshLearning(): void {
  void reconcile();
}

function section(id: string, title: string): HTMLElement | null {
  const body = byId("learning-body");
  if (!body) return null;
  let holder = byId(id);
  if (!holder) {
    holder = el("section", "learning-section");
    holder.id = id;
    body.prepend(holder);
  }
  holder.replaceChildren(el("h2", "", title));
  return holder;
}

/** Self-study and the code changes it leads to. Questions, answers and
 *  lesson text are local-model output: textContent only, via row()/kv(). */
function paintStudies(snap: LearningSnapshot): void {
  const study = snap.studies;
  const auto = snap.auto_improve;
  if (auto) {
    const holder = section("learning-auto", "Automatic code changes");
    if (holder) {
      const facts = kv();
      facts.add("State", auto.enabled ? (auto.running ? "running" : "stopped") : "off (JARVIS_AUTO_IMPROVE=0)");
      facts.add("Pace", `${auto.started_last_hour} of ${auto.per_hour} runs this hour · ${auto.queued_count} waiting`);
      holder.append(facts.root);
      for (const item of auto.recent.slice(0, 6)) {
        const r = row();
        r.setTitle(item.title);
        r.setSub(item.project);
        r.setNote(item.error ? `could not start (${item.error})` : new Date(item.at * 1000).toLocaleTimeString());
        holder.append(r.root);
      }
    }
  }
  if (!study) return;
  const holder = section("learning-studies", "Self-study");
  if (!holder) return;
  const facts = kv();
  const c = study.counts;
  facts.add("Workers", study.enabled ? `${study.running ? "running" : "stopped"} · ${study.workers} at once` : "off");
  facts.add("Studies", `${c.done} answered · ${c.running} in progress · ${c.queued} queued · deepest ${c.deepest}`);
  facts.add("This session", `${study.studied_this_session} answered · ${study.spawned_this_session} new questions · ${study.lessons_this_session} lessons`);
  if (study.last_error) facts.add("Issue", study.last_error, "warn");
  holder.append(facts.root);
  for (const item of study.now) {
    const r = row();
    r.setTitle(item.question);
    r.setNote("studying now");
    holder.append(r.root);
  }
  for (const item of study.recent.slice(0, 5)) {
    const r = row();
    r.setTitle(item.question);
    r.setSub(item.answer);
    r.setNote(`depth ${item.depth} · ${item.spawned} follow-ups${item.lesson_id ? ` · lesson ${item.lesson_id}` : ""}`);
    holder.append(r.root);
  }
}

function paintResearch(snap: LearningSnapshot): void {
  const research = snap.research;
  const body = byId("learning-body");
  if (!body || !research) return;
  let holder = byId("learning-research");
  if (!holder) {
    holder = el("section", "learning-section");
    holder.id = "learning-research";
    body.append(holder);
  }
  holder.replaceChildren(el("h2", "", "Autonomous market research"));
  const facts = kv();
  facts.add("Research loop", `${research.running ? research.phase : "stopped"} ? ${research.total} registered hypotheses`);
  facts.add("Evidence", `${research.counts.confirmed ?? 0} forward-supported ? ${research.counts.rejected ?? 0} rejected`);
  facts.add("Protocol", "Historical screening, then 30 nonoverlapping prospective paper signal baskets. Research does not place orders.");
  if (research.last_error) facts.add("Research issue", research.last_error, "warn");
  holder.append(facts.root);
  for (const idea of research.hypotheses.slice(-6)) {
    const item = row();
    item.setTitle(idea.title);
    item.setSub(idea.reason);
    item.setNote(`${idea.status} ? forward ${idea.forward.n}/${idea.forward_target}`);
    holder.append(item.root);
  }
}

function paintTrading(snap: LearningSnapshot): void {
  const data = snap.trading;
  const body = byId("learning-body");
  if (!body || !data) return;
  let holder = byId("learning-trading");
  if (!holder) {
    holder = el("section", "learning-section"); holder.id = "learning-trading"; body.append(holder);
  }
  holder.replaceChildren(el("h2", "", "Trading accuracy and paper evidence"));
  const facts = kv();
  facts.add("Automatic review", `${data.running ? data.phase : "stopped"} | ${data.outcomes ?? "unknown"} cost-adjusted paper outcomes`);
  if (data.last_error) facts.add("Review issue", data.last_error, "warn");
  if (data.data_error) facts.add("Data issue", data.data_error, "warn");
  if (data.paper_monitor?.issues.length) facts.add("Paper checks", data.paper_monitor.issues.join(", "), "warn");
  facts.add("Event coverage", data.event_provider?.configured ? "Provider configured; each symbol and date interval must pass coverage checks" : "Provider not configured; missing event coverage blocks new paper fills", "warn");
  if (data.paper) {
    facts.add("Paper gateway", `${data.paper.mode} | ${data.paper.halted ? "entries halted" : "awaiting approved candidates"}`);
    facts.add("Simulated cash", `$${data.paper.cash.toFixed(2)} | reserved $${data.paper.reserved_cash.toFixed(2)}`);
  }
  if (data.risk) {
    facts.add("Portfolio coverage", data.risk.complete ? "Complete for supported positions" : "Incomplete - unknown exposures remain", data.risk.complete ? "ok" : "warn");
    for (const [environment, group] of Object.entries(data.risk.groups)) {
      facts.add(`${environment} exposure`, `equity $${group.equity.toFixed(0)} | known gross dollar delta $${group.known_gross_delta_dollars.toFixed(0)} | ${group.unknown_positions} unverified positions`);
    }
    facts.add("Unavailable accounts", String(data.risk.unavailable_accounts.length));
  }
  holder.append(facts.root);
  if (data.paper) {
    const halted = data.paper.halted;
    holder.append(button(halted ? "Resume local paper entries" : "Halt local paper entries", async () => {
      try { await setPaperHalt(!halted); say(halted ? "Local paper entries resumed." : "Local paper entries halted; exits remain active."); }
      catch (error) { say(String(error)); }
      await reconcile();
    }));
  }
  for (const candidate of data.candidates.slice(0, 6)) {
    const item = row();
    item.setTitle(`${candidate.symbol} | ${candidate.instrument} | prospective candidate`);
    item.setSub(candidate.payload.legs.map(leg => `${leg.side} ${leg.symbol}`).join(" / "));
    item.setNote(`Full debit risk $${candidate.payload.risk_per_unit.toFixed(2)} per unit, plus costs. Registered ${new Date(candidate.created * 1000).toLocaleString()}`);
    if (Date.now() / 1000 - candidate.created <= 300 && candidate.payload.risk_per_unit <= 498 && !data.paper?.halted) {
      item.addTrail(button("Approve 1 local paper unit", async () => {
        if (!window.confirm(`Approve one LOCAL PAPER experiment for ${candidate.symbol}? Full debit risk $${candidate.payload.risk_per_unit.toFixed(2)} plus assumed fees. This is unvalidated exploration. Data, event, lifecycle and liquidity checks can prevent a simulated fill.`)) return;
        try { await approvePaperExperiment(candidate.id); say("Local paper experiment accepted. No broker order was placed."); }
        catch (error) { say(String(error)); }
        await reconcile();
      }));
    }
    holder.append(item.root);
  }
  for (const assessment of data.assessments.slice(-8)) {
    const item = row();
    item.setTitle(`${assessment.strategy} | ${assessment.instrument} | ${assessment.regime}`);
    item.setSub(`${assessment.action}: ${assessment.reasons.join(", ") || "evidence criteria met for paper only"}`);
    item.setNote(`${assessment.stats.n} independent samples | mean ${assessment.stats.net_mean.toFixed(3)}R | ${assessment.drift ? "deterioration detected" : "no deterioration flag"}`);
    holder.append(item.root);
  }
}
