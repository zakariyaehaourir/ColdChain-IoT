const searchInput = document.querySelector("#sensor-search");
const historyRows = document.querySelectorAll(".history-row");
const noSearchResults = document.querySelector("#no-search-results");

if (searchInput && historyRows.length && noSearchResults) {
    searchInput.addEventListener("input", () => {
        const searchTerm = searchInput.value.trim().toLocaleLowerCase();
        let visibleRows = 0;

        historyRows.forEach((row) => {
            const matches = row.textContent.toLocaleLowerCase().includes(searchTerm);
            row.hidden = !matches;
            if (matches) visibleRows += 1;
        });

        noSearchResults.hidden = visibleRows > 0;
    });
}

function formatAge(seconds) {
    if (seconds <= 1) {
        return "quelques secondes";
    }
    if (seconds < 60) {
        return `${seconds} s`;
    }
    if (seconds < 3600) {
        const minutes = Math.floor(seconds / 60);
        const remainingSeconds = seconds % 60;
        return `${minutes} min${remainingSeconds ? ` ${remainingSeconds} s` : ""}`;
    }
    if (seconds < 86400) {
        const hours = Math.floor(seconds / 3600);
        const remainingMinutes = Math.floor((seconds % 3600) / 60);
        return `${hours} h${remainingMinutes ? ` ${remainingMinutes} min` : ""}`;
    }
    const days = Math.floor(seconds / 86400);
    return `${days} jour${days > 1 ? "s" : ""}`;
}

const syncTimes = document.querySelectorAll("time[data-sync-age]");

if (syncTimes.length) {
    const updateSyncAges = () => {
        const now = Date.now();

        syncTimes.forEach((element) => {
            const receivedAt = new Date(element.dateTime);
            if (Number.isNaN(receivedAt.getTime())) {
                return;
            }
            const seconds = Math.max(0, Math.floor((now - receivedAt.getTime()) / 1000));
            element.textContent = `Il y a ${formatAge(seconds)}`;
        });
    };

    updateSyncAges();
    window.setInterval(updateSyncAges, 1000);
}
