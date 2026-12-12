// Title/board/date search that runs in the browser over /search.json. No server, no tracking.
(function () {
  const $ = (id) => document.getElementById(id);
  const q = $("q"), fb = $("fb"), fk = $("fk"), fy = $("fy"), res = $("res"), count = $("count");
  const params = new URLSearchParams(location.search);
  q.value = params.get("q") || "";
  const MAX = 300;
  const MONTHS = ["", "January", "February", "March", "April", "May", "June", "July", "August",
                  "September", "October", "November", "December"];
  let docs = [], boards = [];

  function pretty(d) {
    if (!d) return "unknown";
    const approx = d[0] === "~", s = d.replace("~", "");
    const [y, m, day] = s.split("-");
    if (day) return (approx ? "about " : "") + MONTHS[+m] + " " + (+day) + ", " + y;
    if (m) return "uploaded " + MONTHS[+m] + " " + y;
    return s;
  }
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function run() {
    const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    const b = fb.value, k = fk.value, y = fy.value;
    const hits = [];
    for (const d of docs) {
      if (b !== "" && d[1] !== +b) continue;
      if (k && d[2] !== k) continue;
      if (y && d[3].replace("~", "").slice(0, 4) !== y) continue;
      if (words.length && !words.every((w) => d.hay.includes(w))) continue;
      hits.push(d);
    }
    hits.sort((a, c) => (c[3].replace("~", "") > a[3].replace("~", "") ? 1 : -1));
    count.textContent = hits.length.toLocaleString() + " document" + (hits.length === 1 ? "" : "s") +
      (hits.length > MAX ? ", showing the newest " + MAX : "");
    res.innerHTML = hits.slice(0, MAX).map((d) =>
      '<tr><td class="nw">' + esc(pretty(d[3])) + "</td><td>" + esc(boards[d[1]][1]) +
      (d[5] ? " (sub.)" : "") + '</td><td><a href="' + d[4] + '">' + esc(d[0]) + "</a></td></tr>").join("");
    const p = new URLSearchParams();
    if (q.value) p.set("q", q.value);
    history.replaceState(null, "", location.pathname + (p.toString() ? "?" + p : ""));
  }

  fetch("/search.json").then((r) => r.json()).then((data) => {
    boards = data.boards;
    docs = data.docs;
    const years = new Set();
    for (const d of docs) {
      const yr = d[3].replace("~", "").slice(0, 4);
      if (/^\d{4}$/.test(yr)) years.add(yr);
      d.hay = (d[0] + " " + boards[d[1]][1] + " " + d[2] + " " + d[3] + " " + pretty(d[3])).toLowerCase();
    }
    boards.map((bd, i) => [bd[1], i]).sort().forEach(([n, i]) => {
      fb.add(new Option(n, i));
    });
    [...years].sort().reverse().forEach((yr) => fy.add(new Option(yr, yr)));
    run();
  }).catch(() => { count.textContent = "Search data could not be loaded."; });

  let t;
  q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(run, 120); });
  [fb, fk, fy].forEach((el) => el.addEventListener("change", run));
  $("sf").addEventListener("submit", (e) => { e.preventDefault(); run(); });
})();
