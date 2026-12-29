// Keyboard access and ARIA roles for every dcc.Tabs bar (bd ReEquity-fmx).
//
// Dash 4.5 renders dcc.Tabs as div.tab-container > div.tab > span: no role,
// no tabindex, no selected state, so the navigation could not be reached
// from the keyboard and a screen reader heard a row of plain text (audit
// 2026-12-29, L4). dcc.Tab has no prop for any of this, so it is added here:
//
//   container  role="tablist" + aria-label
//   each tab   role="tab", aria-selected, roving tabindex (0 on the selected
//              tab, -1 on the rest), so Tab enters the bar once
//   keys       Left/Right (and Up/Down) move between the visible tabs,
//              Home/End jump, Enter/Space select (a click, which is what
//              dcc.Tabs listens for)
//
// Dash re-renders tabs on every selection, so a MutationObserver re-applies
// the attributes; applying is idempotent.
(function () {
    var LIST_LABELS = {
        "nav-groups": "Sections",
        "main-tabs": "Screens",
    };

    function visible(el) {
        return el.offsetParent !== null;
    }

    function listLabel(list) {
        if (list.id && LIST_LABELS[list.id]) {
            return LIST_LABELS[list.id];
        }
        return list.id ? list.id.replace(/-/g, " ") : "Tabs";
    }

    function tabsOf(list) {
        return Array.prototype.filter.call(list.children, function (el) {
            return el.classList.contains("tab");
        });
    }

    function apply() {
        var lists = document.querySelectorAll(".tab-container");
        Array.prototype.forEach.call(lists, function (list) {
            if (list.getAttribute("role") !== "tablist") {
                list.setAttribute("role", "tablist");
            }
            if (!list.hasAttribute("aria-label")) {
                list.setAttribute("aria-label", listLabel(list));
            }
            tabsOf(list).forEach(function (tab) {
                var selected = tab.classList.contains("tab--selected");
                if (tab.getAttribute("role") !== "tab") {
                    tab.setAttribute("role", "tab");
                }
                if (tab.getAttribute("aria-selected") !== String(selected)) {
                    tab.setAttribute("aria-selected", String(selected));
                }
                var index = selected ? "0" : "-1";
                if (tab.getAttribute("tabindex") !== index) {
                    tab.setAttribute("tabindex", index);
                }
            });
        });
    }

    function onKey(event) {
        var tab = event.target;
        if (!tab || !tab.classList || !tab.classList.contains("tab")) {
            return;
        }
        var list = tab.parentElement;
        if (!list || !list.classList.contains("tab-container")) {
            return;
        }
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            tab.click();
            return;
        }
        var tabs = tabsOf(list).filter(visible);
        var at = tabs.indexOf(tab);
        if (at < 0) {
            return;
        }
        var next = null;
        if (event.key === "ArrowRight" || event.key === "ArrowDown") {
            next = tabs[(at + 1) % tabs.length];
        } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
            next = tabs[(at - 1 + tabs.length) % tabs.length];
        } else if (event.key === "Home") {
            next = tabs[0];
        } else if (event.key === "End") {
            next = tabs[tabs.length - 1];
        }
        if (next) {
            event.preventDefault();
            tabs.forEach(function (t) {
                t.setAttribute("tabindex", t === next ? "0" : "-1");
            });
            next.focus();
        }
    }

    var queued = false;
    function schedule() {
        if (queued) {
            return;
        }
        queued = true;
        window.requestAnimationFrame(function () {
            queued = false;
            apply();
        });
    }

    function start() {
        apply();
        new MutationObserver(schedule).observe(document.body, {
            childList: true,
            subtree: true,
            attributes: true,
            attributeFilter: ["class"],
        });
        document.addEventListener("keydown", onKey);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", start);
    } else {
        start();
    }
})();
