import "./style.css";
import {
  createIcons,
  SunMoon,
  Menu,
  SquarePen,
  LayoutDashboard,
  PenLine,
  CalendarDays,
  History,
  Blocks,
  CreditCard,
  Settings,
  CircleHelp,
  LogOut,
  ChevronLeft,
  ChevronRight,
  ArrowRight,
  Eye,
  CalendarClock,
} from "lucide";
import { count, matches, monday } from "./model";
createIcons({
  icons: {
    SunMoon,
    Menu,
    SquarePen,
    LayoutDashboard,
    PenLine,
    CalendarDays,
    History,
    Blocks,
    CreditCard,
    Settings,
    CircleHelp,
    LogOut,
    ChevronLeft,
    ChevronRight,
    ArrowRight,
    Eye,
    CalendarClock,
  },
  attrs: { "aria-hidden": "true" },
});
const el = <T extends HTMLElement = HTMLElement>(
  s: string,
  root: ParentNode = document,
) => root.querySelector<T>(s)!;
const all = <T extends HTMLElement = HTMLElement>(
  s: string,
  root: ParentNode = document,
) => Array.from(root.querySelectorAll<T>(s));
const menu = el("#menu, .public-menu");
const navigation = el("#rail, #product-links");
navigation?.addEventListener("click", () => {
  if (menu?.matches(".public-menu")) toggleMenu(false);
});
function toggleMenu(open: boolean) {
  menu.setAttribute("aria-expanded", String(open));
  navigation.classList.toggle("open", open);
}
menu?.addEventListener("click", () =>
  toggleMenu(menu.getAttribute("aria-expanded") !== "true"),
);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && menu?.getAttribute("aria-expanded") === "true") {
    toggleMenu(false);
    menu.focus();
  }
});
function theme(mode: string) {
  document.documentElement.dataset.theme = mode;
  try {
    localStorage.setItem("sp-theme", mode);
  } catch {
    /* storage is optional */
  }
  all<HTMLInputElement>("[name=appearance]").forEach(
    (input) => (input.checked = input.value === mode),
  );
}
theme(document.documentElement.dataset.theme || "system");
el(".theme")?.addEventListener("click", () =>
  theme(
    getComputedStyle(document.documentElement).colorScheme === "dark"
      ? "light"
      : "dark",
  ),
);
all<HTMLInputElement>("[name=appearance]").forEach(
  (i) => (i.onchange = () => theme(i.value)),
);
for (const studio of all(".studio")) {
  const switcher = el(".switch", studio);
  switcher.hidden = false;
  const buttons = all("button", switcher);
  buttons.forEach(
    (button, index) =>
      (button.onclick = () => {
        studio.classList.toggle("show-proof", index === 1);
        buttons.forEach((b) =>
          b.setAttribute("aria-pressed", String(b === button)),
        );
      }),
  );
  const text = el<HTMLTextAreaElement>(
    'textarea[data-preview="updatePreview"]',
    studio,
  );
  const from = el<HTMLSelectElement>("select", studio);
  const max = Number(studio.dataset.limit);
  function updatePreview() {
    const length = count(text.value);
    const over = length > max;
    el(".post-preview", studio).textContent =
      text.value.trim() || "Your preview will appear as you write.";
    const author = from?.selectedOptions[0]?.textContent?.trim();
    if (author && from.value) {
      el(".author", studio).textContent = author;
      el(".avatar", studio).textContent = author[0];
    }
    el(".count", studio).textContent = length + " / " + max + " characters";
    el(".count", studio).classList.toggle("error", over);
    text.setCustomValidity(
      over
        ? "Shorten your post before continuing."
        : text.required && !length
          ? "Write a post before continuing."
          : "",
    );
  }
  text.addEventListener("input", updatePreview);
  from?.addEventListener("change", updatePreview);
  updatePreview();
  const later = el<HTMLInputElement>("#later", studio);
  if (later) {
    const form = el<HTMLFormElement>("form", studio);
    const timing = el<HTMLFieldSetElement>(".timing", studio);
    function mode() {
      timing.disabled = timing.hidden = !later.checked;
      form.action = later.checked ? "/schedule" : "/publish";
      el("button[type=submit]", form).textContent = later.checked
        ? "Review schedule"
        : "Review post";
    }
    all<HTMLInputElement>("[name=delivery]", studio).forEach(
      (r) => (r.onchange = mode),
    );
    mode();
  }
}
const dialog = el<HTMLDialogElement>("dialog");
for (const form of all<HTMLFormElement>("main form")) {
  const action = form.getAttribute("action") || location.pathname;
  const warning =
    form.dataset.confirm ||
    (action.startsWith("/disconnect/")
      ? "Disconnect this profile? Authorized posts may still go out."
      : action.endsWith("/cancel")
        ? "Request cancellation? An authorized action may still complete."
        : action === "/account/delete"
          ? "Permanently delete this account and its posts here?"
          : action === "/integrations/mcp"
            ? "Revoke all active MCP access?"
            : "");
  const button = el<HTMLButtonElement>("button:not([type=button])", form);
  if (!button || action === "/account/export") continue;
  let approved = false;
  form.addEventListener("submit", (e) => {
    const studio = form.closest(".studio");
    if (!approved && (warning || studio)) {
      e.preventDefault();
      const publish = form.getAttribute("action") === "/publish";
      const time = el<HTMLInputElement>("[name=local_time]", form);
      const zone = el<HTMLInputElement>("[name=timezone]", form);
      el("#dialog-title").textContent = studio
        ? publish
          ? "Publish now?"
          : "Confirm schedule"
        : button.textContent!.trim();
      el("#reason").textContent = studio
        ? el(".author", studio).textContent +
          " · " +
          (publish
            ? "LinkedIn may not allow recall."
            : time.value.replace("T", " ") + " · " + zone.value)
        : warning;
      el(".proof").textContent = studio
        ? el<HTMLTextAreaElement>("textarea", form).value.trim()
        : "";
      const yes = el<HTMLButtonElement>("[value=yes]", dialog);
      yes.textContent = studio
        ? publish
          ? "Publish to LinkedIn"
          : location.pathname.endsWith("/edit")
            ? "Save schedule"
            : "Schedule post"
        : "Confirm";
      yes.classList.toggle("danger", !!warning);
      dialog.returnValue = "";
      dialog.onclose = () => {
        if (dialog.returnValue !== "yes") return;
        const field = el<HTMLInputElement>("[name=confirm_publish]", form);
        if (publish && field) field.value = "yes";
        approved = true;
        form.requestSubmit(button);
        approved = false;
        if (field) field.value = "";
      };
      dialog.showModal();
      return;
    }
    if (form.hasAttribute("aria-busy")) {
      e.preventDefault();
      return;
    }
    form.setAttribute("aria-busy", "true");
    button.setAttribute("aria-disabled", "true");
  });
}
window.addEventListener("pageshow", (e) => {
  if (e.persisted && document.querySelector(".workspace")) location.reload();
});
const filters = el("#filters");
if (filters) {
  const rows = all(".ledger article");
  const value = (name: string) => el<HTMLInputElement>("#" + name).value;
  let page = 0;
  function filter() {
    const found = rows.filter((r) =>
      matches(
        r.dataset.status!,
        r.dataset.date!,
        el(".post-text", r).textContent!,
        value("status"),
        value("day"),
        value("query"),
      ),
    );
    const visible = found.slice(page * 8, page * 8 + 8);
    rows.forEach((r) => (r.hidden = !visible.includes(r)));
    el("#results").textContent = found.length
      ? page * 8 + 1 + "–" + (page * 8 + visible.length) + " of " + found.length
      : "No matching posts. Try changing your filters.";
    el<HTMLButtonElement>("#prev").disabled = !page;
    el<HTMLButtonElement>("#next").disabled = page * 8 + 8 >= found.length;
  }
  filters.oninput = () => {
    page = 0;
    filter();
  };
  el("#prev").onclick = () => {
    page--;
    filter();
  };
  el("#next").onclick = () => {
    page++;
    filter();
  };
  filter();
}
const week = el("#week");
if (week) {
  const rows = all("[data-due]");
  let offset = 0;
  const today = new Date().toLocaleDateString("sv-SE");
  function draw() {
    const dates = monday(today, offset);
    el("#range").textContent = dates[0] + " – " + dates[6];
    week.replaceChildren();
    for (const date of dates) {
      const day = document.createElement("div");
      const label = document.createElement("strong");
      label.textContent = new Date(date + "T12:00:00Z").toLocaleDateString(
        "en-GB",
        { weekday: "short", day: "numeric", timeZone: "UTC" },
      );
      day.append(label);
      if (date === today) day.className = "today";
      for (const row of rows.filter((r) => r.dataset.due === date)) {
        const link = document.createElement("a");
        link.href = "#" + row.id;
        link.textContent =
          row.dataset.hour +
          " " +
          el(".post-text", row).textContent!.slice(0, 40);
        day.append(link);
      }
      week.append(day);
    }
  }
  el("#earlier").onclick = () => {
    offset--;
    draw();
  };
  el("#later-week").onclick = () => {
    offset++;
    draw();
  };
  el("#up-next")?.addEventListener("click", () => {
    offset =
      (Date.parse(monday(rows[0].dataset.due!)[0]) -
        Date.parse(monday(today)[0])) /
      604800000;
    draw();
  });
  el("#today").onclick = () => {
    offset = 0;
    draw();
  };
  draw();
}
