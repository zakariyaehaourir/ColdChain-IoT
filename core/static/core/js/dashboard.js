const live = document.getElementById("dashboard-live");
const statusLabel = document.getElementById("refresh-status");
const colors = ["#0e7490", "#6a51a4", "#5e6d42", "#a34e27", "#5069a5", "#875060"];
const clock = new Intl.DateTimeFormat("fr-MA", {
    hour: "2-digit", minute: "2-digit", timeZone: "Africa/Casablanca",
});
const metricLabels = { temperature: "Température (°C)", humidity: "Humidité (%)" };

let metric = "temperature";
let chart;
let updating = false;

function updateChart() {
    const { from, to, series } = JSON.parse(document.getElementById("fleet-data").textContent);
    const frame = live.querySelector("[data-trend-frame]");
    const empty = live.querySelector("[data-trend-empty]");
    const legend = live.querySelector("[data-series-legend]");
    const datasets = series.map(({ name, points }, index) => {
        const color = colors[index % colors.length];
        return {
            label: name,
            data: points.map((point) => ({ x: point.at, y: point[metric] })),
            borderColor: color,
            backgroundColor: color,
            borderDash: index >= colors.length ? [5, 3] : [],
            borderWidth: 2,
            pointRadius: 2,
            pointHoverRadius: 4,
        };
    }).filter(({ data }) => data.some(({ y }) => y !== null));

    const visible = Boolean(window.Chart && datasets.length);
    frame.hidden = legend.hidden = !visible;
    empty.hidden = visible;
    live.querySelector("[data-metric-switch]").hidden = !window.Chart;
    live.querySelectorAll("[data-metric]").forEach((button) => {
        button.setAttribute("aria-pressed", String(button.dataset.metric === metric));
    });
    if (!visible) {
        empty.textContent = window.Chart
            ? "Aucune mesure exploitable sur les 6 dernières heures."
            : "Graphique indisponible. Consultez le registre pour les dernières mesures.";
        return;
    }
    frame.querySelector("canvas").setAttribute("aria-label", `${metricLabels[metric]} · 6 dernières heures`);

    legend.replaceChildren(...datasets.map(({ label, borderColor }) => {
        const item = document.createElement("li");
        const swatch = document.createElement("span");
        swatch.style.backgroundColor = borderColor;
        swatch.setAttribute("aria-hidden", "true");
        item.append(swatch, label);
        return item;
    }));

    if (!chart) {
        chart = new Chart("fleet-trend", {
            type: "line",
            data: { datasets },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                parsing: false,
                animation: false,
                locale: "fr-MA",
                interaction: { mode: "nearest", intersect: false },
                plugins: {
                    legend: { display: false },
                    tooltip: { callbacks: { title: ([point]) => clock.format(point.parsed.x) } },
                },
                scales: {
                    x: { type: "linear", min: from, max: to, ticks: { maxTicksLimit: 7, callback: (value) => clock.format(value) }, grid: { display: false } },
                    y: { title: { display: true, text: metricLabels[metric] }, grid: { color: "#e2e8ed" } },
                },
            },
        });
    } else {
        chart.data.datasets = datasets;
        chart.options.scales.x.min = from;
        chart.options.scales.x.max = to;
        chart.options.scales.y.title.text = metricLabels[metric];
        chart.resize();
        chart.update("none");
    }
}

function updateFragment(fragment) {
    const focus = document.activeElement;
    const control = focus.closest("#dashboard-live") ? {
        href: focus.getAttribute("href"),
        metric: focus.dataset.metric,
        container: focus.classList.contains("register-scroll"),
    } : null;
    const scroll = live.querySelector(".register-scroll").scrollLeft;
    for (const selector of ["[data-model]", "[data-trend-frame]"]) {
        const placeholder = fragment.querySelector(selector);
        const existing = live.querySelector(selector);
        if (placeholder && existing) placeholder.replaceWith(existing);
    }
    live.replaceChildren(fragment);
    live.querySelector(".register-scroll").scrollLeft = scroll;
    if (control) {
        const focusTarget = focus.isConnected ? focus : [...live.querySelectorAll("a, button, .register-scroll")]
            .find((item) => (
                (control.href && item.getAttribute("href") === control.href)
                || (control.metric && item.dataset.metric === control.metric)
                || (control.container && item.classList.contains("register-scroll"))
            ));
        focusTarget?.focus({ preventScroll: true });
    }
    updateChart();
    live.dispatchEvent(new Event("metrics:updated"));
}

async function refresh() {
    if (document.hidden || updating) return;
    updating = true;
    try {
        const url = new URL(live.dataset.fragmentUrl, location.href);
        const selected = new URLSearchParams(location.search).get("fridge");
        if (selected) url.searchParams.set("fridge", selected);
        const response = await fetch(url, { cache: "no-store", redirect: "error", signal: AbortSignal.timeout(10000) });
        if (!response.ok) throw new Error("Actualisation indisponible");
        const next = document.createElement("template");
        next.innerHTML = await response.text();
        if (!next.content.querySelector("#fleet-data")) throw new Error("Réponse inattendue");
        updateFragment(next.content);
        statusLabel.textContent = "Actualisation toutes les 15 s";
    } catch {
        statusLabel.textContent = "Actualisation interrompue · dernières données affichées";
    } finally {
        updating = false;
    }
}

live.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-metric]");
    if (button) {
        metric = button.dataset.metric;
        updateChart();
    }
});
updateChart();
window.setInterval(refresh, 15000);
