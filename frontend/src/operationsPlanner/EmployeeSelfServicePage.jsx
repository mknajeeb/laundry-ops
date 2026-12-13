import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import axios from "axios";
import { getWashproApiBase } from "../api";
import { useI18n } from "../i18n/I18nContext";
import MobilePinHeader from "../opsMobile/MobilePinHeader";
import { clearPinHubSession, loadPinHubSession, pinHubMenuPath } from "../utils/pinHubSession";
import { companyDisplayName } from "./plannerClipboard";
import { employeeWeekHtml, employeeWeekModel } from "./plannerScheduleDocument";
import "./operationsPlanner.css";

function client() {
  return axios.create({ baseURL: getWashproApiBase() });
}

export default function EmployeeSelfServicePage({ section }) {
  const navigate = useNavigate();
  const { locale } = useI18n();
  const session = loadPinHubSession();
  const slug = session?.organization_slug || "";
  const companyName = companyDisplayName(session?.organization_name || slug);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [pin, setPin] = useState("");
  const [dob, setDob] = useState("");
  const [stepUp, setStepUp] = useState("");

  useEffect(() => {
    if (!session?.token || section === "paystubs") return undefined;
    let cancel = false;
    const path = section === "hours" ? "/api/public/attendance/pin-planner/hours" : "/api/public/attendance/pin-planner/schedule";
    client()
      .get(path, { headers: { "X-Pin-Hub-Token": session.token } })
      .then((response) => {
        if (!cancel) setData(response.data);
      })
      .catch((err) => {
        if (!cancel) setError(err.response?.data?.error || err.message);
      });
    return () => {
      cancel = true;
    };
  }, [section, session?.token]);

  async function verify(event) {
    event.preventDefault();
    setStepUp("");
    const response = await client().post(
      "/api/public/attendance/pin-planner/paystub/step-up",
      { pin, date_of_birth: dob, hub_token: session?.token },
      { headers: { "X-Pin-Hub-Token": session?.token }, validateStatus: () => true },
    );
    if (!response.data?.ok) {
      setError(response.data?.error || "Verification failed");
      return;
    }
    setStepUp(response.data.step_up_token);
    const list = await client().get("/api/public/attendance/pin-planner/paystubs", {
      headers: { "X-Pin-Hub-Token": session.token, "X-Paystub-Step-Up": response.data.step_up_token },
    });
    setData(list.data);
    setPin("");
  }

  async function openDocument(doc) {
    const response = await client().get(`/api/public/attendance/pin-planner/paystubs/${doc.batch_id}/${doc.line_id}`, {
      headers: { "X-Pin-Hub-Token": session.token, "X-Paystub-Step-Up": stepUp },
      responseType: "text",
    });
    const popup = window.open("", "_blank");
    if (!popup) return;
    popup.document.write(response.data);
    popup.document.close();
  }

  const schedule = data?.schedule;
  const title = section === "hours" ? "My worked hours" : section === "paystubs" ? "My paystubs" : "My schedule";

  return (
    <div className="ops-planner">
      <MobilePinHeader
        title={title}
        identity={session?.employee_name || ""}
        onBack={() => navigate(pinHubMenuPath(slug), { replace: true })}
        onLock={() => {
          clearPinHubSession();
          navigate(`/pin/${encodeURIComponent(slug)}`, { replace: true });
        }}
        backLabel="Home"
      />
      <div className="ops-main" style={{ gridTemplateColumns: "1fr" }}>
        {!session?.token ? <p>Enter your PIN on the employee menu first.</p> : null}
        {error ? <p className="ops-warn">{error}</p> : null}
        {data && data.visible === false ? <p>This section is not available on your PIN.</p> : null}
        {section === "schedule" && schedule ? (
          <PublishedWeek schedule={schedule} employeeName={session?.employee_name || "My schedule"} orgName={companyName} locale={locale} />
        ) : null}
        {section === "hours" && data?.visible ? (
          <section className="ops-board">
            <p>Recorded hours: {data.actual_hours}</p>
            <p>{data.scheduled_hours_note}</p>
            <p>{data.overtime_note || `Regular ${data.regular_hours} · overtime ${data.overtime_hours}`}</p>
          </section>
        ) : null}
        {section === "paystubs" ? (
          <section className="ops-board">
            {!stepUp ? (
              <form onSubmit={verify}>
                <p>Paystubs stay off until a separate review. A PIN and date of birth are not accepted on a shared device. A one-time code is issued to the employee, and it works for that employee only.</p>
                <input value={pin} onChange={(event) => setPin(event.target.value)} inputMode="numeric" autoComplete="off" placeholder="PIN" />
                <input value={dob} onChange={(event) => setDob(event.target.value)} type="date" />
                <button type="submit">Continue</button>
              </form>
            ) : (
              (data?.documents || []).map((doc) => (
                <button key={`${doc.batch_id}-${doc.line_id}`} type="button" onClick={() => openDocument(doc)}>
                  {doc.pay_period_start} – {doc.pay_period_end}
                </button>
              ))
            )}
            {stepUp && data?.documents?.length === 0 ? <p>No finalized W-2 paystub is on file.</p> : null}
          </section>
        ) : null}
      </div>
    </div>
  );
}

export function PublishedWeek({ schedule, employeeName, orgName, locale }) {
  const model = employeeWeekModel({
    employeeName,
    orgName: companyDisplayName(orgName),
    weekStart: schedule.week_start,
    status: "published",
    publishedRevision: schedule.published_revision,
    locale,
    roleChoices: schedule.role_choices,
    entries: schedule.entries || [],
    tasks: schedule.responsibilities || [],
    includeBreaks: true,
    includeTasks: true,
  });
  return (
    <section className="ops-board ops-published-week" aria-label="Published week">
      <p>{model.weekLabel} · {model.publishedRevision ? `Published revision ${model.publishedRevision}` : "Published"}</p>
      <p>{model.days.some((day) => day.open) ? model.hoursCaption : `${model.net} net hours · ${model.gross} gross hours`}</p>
      {model.days.map((day) => (
        <article key={day.dow}>
          <h2>{day.name}</h2>
          {day.off ? <p>Day off</p> : day.shifts.map((shift) => (
            <div className="ops-published-shift" key={`${shift.start}-${shift.end}`}>
              <strong>{shift.when}</strong>
              {shift.role ? <div>{shift.role}</div> : null}
              {shift.breaks ? <div>Break {shift.breaks}</div> : null}
            </div>
          ))}
          {day.tasks.map((task) => (
            <p key={`${task.name}-${task.when}`} className="ops-published-task"><span>{task.name}</span><span>{task.when}</span></p>
          ))}
          <p>{day.open ? day.hoursCaption : `${day.net} net · ${day.gross} gross`}</p>
        </article>
      ))}
      <button
        type="button"
        onClick={() => {
          const popup = window.open("", "_blank");
          if (!popup) return;
          popup.document.write(employeeWeekHtml(model));
          popup.document.close();
          popup.print();
        }}
      >
        Print
      </button>
    </section>
  );
}
