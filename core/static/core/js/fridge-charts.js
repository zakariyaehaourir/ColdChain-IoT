const readJson = (id) => JSON.parse(document.getElementById(id).textContent);
const time = new Intl.DateTimeFormat("fr-MA", {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Africa/Casablanca",
});

function drawSeries(metric, label, color, band) {
    const canvas = document.getElementById(`${metric}-chart`);
    const data = readJson(`${metric}-data`).map(({x, y}) => ({ x: Date.parse(x), y }));
    if (!window.Chart || !data.some((point) => point.y !== null)) {
        canvas.parentElement.hidden = true;
        const message = canvas.parentElement.nextElementSibling;
        message.hidden = false;
        message.textContent = window.Chart ? "Aucune mesure dans cette période." : "Graphique indisponible.";
        return;
    }

    const temperatureBand = {
        id: "temperature-band",
        beforeDatasetsDraw({ctx, chartArea, scales}) {
            if (!band) return;
            const top = Math.max(chartArea.top, scales.y.getPixelForValue(band[1]));
            const bottom = Math.min(chartArea.bottom, scales.y.getPixelForValue(band[0]));
            ctx.save();
            ctx.fillStyle = "rgba(13, 148, 105, 0.14)";
            ctx.fillRect(chartArea.left, top, chartArea.width, bottom - top);
            ctx.restore();
        },
    };

    new Chart(canvas, {
        type: "line",
        data: { datasets: [{ label, data, borderColor: color, pointRadius: data.length > 90 ? 0 : 2 }] },
        plugins: [temperatureBand],
        options: {
            responsive: true,
            maintainAspectRatio: false,
            normalized: false,
            parsing: false,
            locale: "fr-MA",
            animation: false,
            interaction: { intersect: false, mode: "nearest", axis: "x" },
            plugins: {
                legend: { display: false },
                tooltip: { callbacks: { title: ([point]) => time.format(point.parsed.x) } },
            },
            scales: {
                x: { type: "linear", ticks: { maxTicksLimit: 5, callback: (value) => time.format(value) } },
                y: { suggestedMin: band?.[0], suggestedMax: band?.[1], title: { display: true, text: label } },
            },
        },
    });
}

drawSeries("temp", "Température (°C)", "#0E7490", readJson("temp-band"));
drawSeries("hum", "Humidité (%)", "#435fc0");
