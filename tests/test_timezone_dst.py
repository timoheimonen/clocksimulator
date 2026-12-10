from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests.helpers import (
    install_test_clock,
    navigate_clock_page,
    open_page,
    seed_local_storage,
    set_test_time,
)


SPRING_DST_TIME = "2026-03-29T01:30:00Z"
FALL_DST_TIME = "2026-10-25T01:30:00Z"
MIDNIGHT_OFFSET_TIME = "2026-03-28T18:30:00Z"
DST_TIMES = [
    pytest.param(SPRING_DST_TIME, id="spring"),
    pytest.param(FALL_DST_TIME, id="fall"),
]


def install_hour_cycle_fallback(page: Page) -> None:
    page.add_init_script("""
        (function() {
            const OriginalDateTimeFormat = Intl.DateTimeFormat;
            const fallbackFormatters = new WeakSet();
            const originalFormatToParts = OriginalDateTimeFormat.prototype.formatToParts;
            window.__hourCycleFallback = {
                optionsRemoved: 0,
                formatToPartsCalls: 0,
                dayPeriodParts: 0
            };

            function prepareArguments(args) {
                const copiedArgs = Array.from(args);
                const options = copiedArgs[1];
                let removed = false;
                if (options && Object.prototype.hasOwnProperty.call(options, 'hourCycle')) {
                    const copiedOptions = Object.assign({}, options);
                    delete copiedOptions.hourCycle;
                    copiedArgs[1] = copiedOptions;
                    window.__hourCycleFallback.optionsRemoved += 1;
                    removed = true;
                }
                return { args: copiedArgs, removed: removed };
            }

            function trackFormatter(formatter, removed) {
                if (removed) fallbackFormatters.add(formatter);
                return formatter;
            }

            OriginalDateTimeFormat.prototype.formatToParts = function() {
                const parts = originalFormatToParts.apply(this, arguments);
                if (fallbackFormatters.has(this)) {
                    window.__hourCycleFallback.formatToPartsCalls += 1;
                    window.__hourCycleFallback.dayPeriodParts += parts.filter(function(part) {
                        return part.type === 'dayPeriod';
                    }).length;
                }
                return parts;
            };

            Intl.DateTimeFormat = new Proxy(OriginalDateTimeFormat, {
                apply: function(target, thisArg, args) {
                    const prepared = prepareArguments(args);
                    const formatter = Reflect.apply(target, thisArg, prepared.args);
                    return trackFormatter(formatter, prepared.removed);
                },
                construct: function(target, args, newTarget) {
                    const prepared = prepareArguments(args);
                    const formatter = Reflect.construct(target, prepared.args, newTarget);
                    return trackFormatter(formatter, prepared.removed);
                }
            });
        })();
    """)


def hour_cycle_fallback_state(page: Page) -> dict[str, int]:
    return page.evaluate("() => ({ ...window.__hourCycleFallback })")


def assert_hour_cycle_fallback_used(page: Page) -> None:
    state = hour_cycle_fallback_state(page)
    assert state["optionsRemoved"] >= 1
    assert state["formatToPartsCalls"] >= 1
    assert state["dayPeriodParts"] >= 1


def wait_for_single_analog(page: Page) -> None:
    page.wait_for_function("""() => {
        const hour = document.getElementById('hourHand');
        const minute = document.getElementById('minuteHand');
        return hour && minute && hour.style.transform !== '' && minute.style.transform !== '';
    }""")


def single_analog_state(page: Page) -> dict[str, str]:
    wait_for_single_analog(page)
    return page.evaluate("""() => ({
        hour: document.getElementById('hourHand').style.transform,
        minute: document.getElementById('minuteHand').style.transform,
        label: document.getElementById('clock').getAttribute('aria-label')
    })""")


def digital_dashboard_times(page: Page) -> list[str]:
    page.wait_for_function("""() => {
        const times = Array.from(document.querySelectorAll('.digital-grid .digital-time'));
        return times.length > 0 && times.every(time => time.textContent !== '');
    }""")
    return page.evaluate(
        "() => Array.from(document.querySelectorAll('.digital-grid .digital-time')).map(time => time.textContent)"
    )


def digital_dashboard_state(page: Page) -> list[dict[str, str]]:
    digital_dashboard_times(page)
    return page.evaluate("""() => Array.from(
        document.querySelectorAll('.digital-grid .digital-cell')
    ).map(cell => ({
        text: cell.querySelector('.digital-time').textContent,
        datetime: cell.querySelector('.digital-time').getAttribute('datetime'),
        label: cell.getAttribute('aria-label')
    }))""")


def single_digital_state(page: Page) -> dict[str, str]:
    page.wait_for_function(
        "() => document.getElementById('digitalTime').textContent !== ''"
    )
    return page.evaluate("""() => ({
        text: document.getElementById('digitalTime').textContent,
        datetime: document.getElementById('digitalTime').getAttribute('datetime'),
        label: document.getElementById('digitalContainer').getAttribute('aria-label')
    })""")


def update_after_time_change(page: Page, path: str, fixed_time: str) -> None:
    page.clock.set_fixed_time(fixed_time)
    if path:
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
    else:
        page.clock.run_for(1000)


def clock_labels(page: Page, path: str, dashboard: bool) -> list[str]:
    if path:
        selector = ".digital-grid .digital-cell" if dashboard else "#digitalContainer"
    else:
        selector = ".clock-grid .clock-cell svg" if dashboard else "#clock"
    return page.evaluate(
        """selector => Array.from(document.querySelectorAll(selector)).map(
            element => element.getAttribute('aria-label')
        )""",
        selector,
    )


def expected_clock_labels(path: str, dashboard: bool, times: dict[str, str]) -> list[str]:
    shown = {zone: value if path else value[:5] for zone, value in times.items()}
    if dashboard:
        return [zone + ": " + shown[zone] for zone in ("UTC", "New York")]
    return ["The time is " + shown["New York"]]


def wait_for_analog_minute_hands(page: Page, dashboard: bool, expected: str) -> None:
    selector = ".clock-grid .minute-hand" if dashboard else "#minuteHand"
    page.wait_for_function(
        """([selector, expected]) => {
            const hands = Array.from(document.querySelectorAll(selector));
            return hands.length > 0 && hands.every(hand => hand.style.transform === expected);
        }""",
        arg=[selector, expected],
    )


def analog_hand_transforms(page: Page, dashboard: bool) -> list[dict[str, str]]:
    selector = ".clock-grid .clock-cell" if dashboard else ".clock-container"
    return page.evaluate(
        """selector => Array.from(document.querySelectorAll(selector)).map(container => ({
            hour: container.querySelector('.hour-hand').style.transform,
            minute: container.querySelector('.minute-hand').style.transform
        }))""",
        selector,
    )


def analog_daynight_state(page: Page, dashboard: bool) -> list[dict[str, object]]:
    selector = ".clock-grid .clock-cell" if dashboard else ".clock-container"
    return page.evaluate(
        """selector => Array.from(document.querySelectorAll(selector)).map(function (container) {
            const svg = container.querySelector('svg');
            const sun = container.querySelector('.sun-icon');
            const moon = container.querySelector('.moon-icon');
            return {
                label: svg.getAttribute('aria-label'),
                sunVisible: getComputedStyle(sun).display !== 'none',
                moonVisible: getComputedStyle(moon).display !== 'none',
                sunAriaHidden: sun.getAttribute('aria-hidden'),
                moonAriaHidden: moon.getAttribute('aria-hidden')
            };
        })""",
        selector,
    )


def digital_daynight_state(page: Page, dashboard: bool) -> list[dict[str, object]]:
    selector = ".digital-grid .digital-cell" if dashboard else ".digital-container"
    return page.evaluate(
        """selector => Array.from(document.querySelectorAll(selector)).map(function (container) {
            const icon = container.querySelector('.daynight-mark');
            const time = container.querySelector('time');
            return {
                label: container.getAttribute('aria-label'),
                time: time.textContent,
                state: icon.getAttribute('data-state'),
                visible: getComputedStyle(icon).display !== 'none' &&
                    icon.classList.contains('visible'),
                ariaHidden: icon.getAttribute('aria-hidden'),
                sunVisible: getComputedStyle(icon.querySelector('.daynight-sun')).display !== 'none',
                moonVisible: getComputedStyle(icon.querySelector('.daynight-moon')).display !== 'none'
            };
        })""",
        selector,
    )


@pytest.mark.parametrize(
    ("path", "fixed_time", "expected_time", "expected_hour"),
    [
        pytest.param("", "2026-01-01T00:30:00Z", "00:30", "rotate(15deg)", id="analog-midnight"),
        pytest.param("", "2026-01-01T12:30:00Z", "12:30", "rotate(15deg)", id="analog-noon"),
        pytest.param(
            "/digital/", "2026-01-01T15:30:00Z", "15:30", "rotate(105deg)", id="digital-afternoon"
        ),
    ],
)
def test_hour_cycle_fallback_single_time_boundaries(
    helsinki_page: Page,
    app_url: str,
    path: str,
    fixed_time: str,
    expected_time: str,
    expected_hour: str,
) -> None:
    install_hour_cycle_fallback(helsinki_page)
    open_page(
        helsinki_page,
        app_url,
        {"tz": "UTC"},
        path=path,
        fixed_time=fixed_time,
    )
    if path:
        expected = expected_time + ":00"
        helsinki_page.wait_for_function(
            "expected => document.getElementById('digitalTime').textContent === expected",
            arg=expected,
        )
        assert helsinki_page.evaluate(
            "() => document.getElementById('digitalTime').getAttribute('datetime')"
        ) == expected
    else:
        assert single_analog_state(helsinki_page) == {
            "hour": expected_hour,
            "minute": "rotate(180deg)",
            "label": "The time is " + expected_time,
        }
    assert_hour_cycle_fallback_used(helsinki_page)


@pytest.mark.parametrize("fixed_time", DST_TIMES)
def test_analog_single_timezone_across_helsinki_dst(
    helsinki_page: Page, app_url: str, fixed_time: str
) -> None:
    open_page(
        helsinki_page,
        app_url,
        {"tz": "America/New_York"},
        fixed_time=fixed_time,
    )
    assert single_analog_state(helsinki_page) == {
        "hour": "rotate(285deg)",
        "minute": "rotate(180deg)",
        "label": "The time is 21:30",
    }


@pytest.mark.parametrize("fixed_time", DST_TIMES)
def test_digital_dashboard_across_helsinki_dst(
    helsinki_page: Page, app_url: str, fixed_time: str
) -> None:
    open_page(
        helsinki_page,
        app_url,
        {"tz": "UTC,America/New_York"},
        path="/digital/",
        fixed_time=fixed_time,
    )
    assert digital_dashboard_times(helsinki_page) == ["01:30:00", "21:30:00"]


def test_digital_fractional_timezone_offsets(helsinki_page: Page, app_url: str) -> None:
    open_page(
        helsinki_page,
        app_url,
        {"tz": "Asia/Kolkata,Asia/Kathmandu"},
        path="/digital/",
        fixed_time=MIDNIGHT_OFFSET_TIME,
    )
    assert digital_dashboard_times(helsinki_page) == ["00:00:00", "00:15:00"]


def test_local_time_still_uses_browser_timezone(
    helsinki_page: Page, app_url: str
) -> None:
    open_page(helsinki_page, app_url, fixed_time=SPRING_DST_TIME)
    assert single_analog_state(helsinki_page) == {
        "hour": "rotate(135deg)",
        "minute": "rotate(180deg)",
        "label": "The time is 04:30",
    }
    open_page(helsinki_page, app_url, path="/digital/", fixed_time=SPRING_DST_TIME)
    helsinki_page.wait_for_function(
        "() => document.getElementById('digitalTime').textContent === '04:30:00'"
    )
    assert helsinki_page.evaluate(
        "() => document.getElementById('digitalTime').getAttribute('datetime')"
    ) == "04:30:00"


def test_timezone_offset_ignores_epoch_milliseconds(helsinki_page: Page, app_url: str) -> None:
    open_page(
        helsinki_page,
        app_url,
        {"tz": "America/New_York"},
        path="/digital/",
        fixed_time="2026-03-29T01:30:00.900Z",
    )
    helsinki_page.wait_for_function(
        "() => document.getElementById('digitalTime').textContent === '21:30:00'"
    )
    assert helsinki_page.evaluate(
        "() => document.getElementById('digitalTime').getAttribute('datetime')"
    ) == "21:30:00"
    set_test_time(
        helsinki_page,
        "2026-03-29T01:30:01.100Z",
        advance_milliseconds=0,
    )
    helsinki_page.evaluate(
        "() => document.dispatchEvent(new Event('visibilitychange'))"
    )
    helsinki_page.wait_for_function(
        "() => document.getElementById('digitalTime').textContent === '21:30:01'"
    )
    assert helsinki_page.evaluate(
        "() => document.getElementById('digitalTime').getAttribute('datetime')"
    ) == "21:30:01"


def test_analog_timezone_preserves_second_hand_mode_and_milliseconds(
    helsinki_page: Page, app_url: str
) -> None:
    open_page(
        helsinki_page,
        app_url,
        {"tz": "America/New_York", "seconds": "smooth"},
        fixed_time="2026-03-29T01:30:00.900Z",
    )
    state = single_analog_state(helsinki_page)
    initial_angle = helsinki_page.evaluate(
        "() => parseFloat(getComputedStyle(document.getElementById('secondHand')).getPropertyValue('--second-angle'))"
    )
    assert state["minute"] == "rotate(180deg)"
    assert initial_angle == pytest.approx(5.4)
    set_test_time(helsinki_page, "2026-03-29T01:30:01.100Z")
    helsinki_page.wait_for_function(
        "() => document.getElementById('minuteHand').style.transform === 'rotate(180.1deg)'"
    )
    advanced_angle = helsinki_page.evaluate(
        "() => parseFloat(getComputedStyle(document.getElementById('secondHand')).getPropertyValue('--second-angle'))"
    )
    assert advanced_angle == pytest.approx(6.6)


NEW_YORK_DST_BOUNDARIES = [
    pytest.param(
        "2026-03-08T06:59:59Z",
        "2026-03-08T07:00:01Z",
        {
            "initial": {"UTC": "06:59:59", "New York": "01:59:59"},
            "final": {"UTC": "07:00:01", "New York": "03:00:01"},
            "finalHour": {"UTC": "rotate(210deg)", "New York": "rotate(90deg)"},
        },
        id="spring-forward",
    ),
    pytest.param(
        "2026-11-01T05:59:59Z",
        "2026-11-01T06:00:01Z",
        {
            "initial": {"UTC": "05:59:59", "New York": "01:59:59"},
            "final": {"UTC": "06:00:01", "New York": "01:00:01"},
            "finalHour": {"UTC": "rotate(180deg)", "New York": "rotate(30deg)"},
        },
        id="fall-back",
    ),
]


@pytest.mark.cross_browser
@pytest.mark.parametrize(
    ("path", "dashboard"),
    [
        pytest.param("", False, id="analog-single"),
        pytest.param("", True, id="analog-dashboard"),
        pytest.param("/digital/", False, id="digital-single"),
        pytest.param("/digital/", True, id="digital-dashboard"),
    ],
)
@pytest.mark.parametrize(("initial_time", "final_time", "expected"), NEW_YORK_DST_BOUNDARIES)
def test_target_timezone_dst_applies_at_transition_instant(
    page: Page,
    app_url: str,
    path: str,
    dashboard: bool,
    initial_time: str,
    final_time: str,
    expected: dict[str, dict[str, str]],
) -> None:
    zones = ("UTC", "New York") if dashboard else ("New York",)
    params = {"tz": "UTC,America/New_York" if dashboard else "America/New_York"}
    open_page(page, app_url, params, path=path, fixed_time=initial_time)
    initial_url = page.url
    if dashboard:
        expected_title = (
            "clocksimulator.com - Digital Dashboard" if path else "clocksimulator.com - Dashboard"
        )
    else:
        expected_title = (
            "clocksimulator.com - Digital - America/New_York"
            if path
            else "clocksimulator.com - America/New_York"
        )
    assert page.title() == expected_title

    if path:
        if dashboard:
            assert digital_dashboard_state(page) == [
                {
                    "text": expected["initial"][zone],
                    "datetime": expected["initial"][zone],
                    "label": zone + ": " + expected["initial"][zone],
                }
                for zone in zones
            ]
        else:
            assert single_digital_state(page) == {
                "text": expected["initial"]["New York"],
                "datetime": expected["initial"]["New York"],
                "label": "The time is " + expected["initial"]["New York"],
            }
    else:
        assert clock_labels(page, path, dashboard) == expected_clock_labels(
            path, dashboard, expected["initial"]
        )

    update_after_time_change(page, path, final_time)
    assert page.url == initial_url

    if path:
        if dashboard:
            assert digital_dashboard_state(page) == [
                {
                    "text": expected["final"][zone],
                    "datetime": expected["final"][zone],
                    "label": zone + ": " + expected["final"][zone],
                }
                for zone in zones
            ]
        else:
            assert single_digital_state(page) == {
                "text": expected["final"]["New York"],
                "datetime": expected["final"]["New York"],
                "label": "The time is " + expected["final"]["New York"],
            }
    else:
        wait_for_analog_minute_hands(page, dashboard, "rotate(0.1deg)")
        assert analog_hand_transforms(page, dashboard) == [
            {"hour": expected["finalHour"][zone], "minute": "rotate(0.1deg)"}
            for zone in zones
        ]
        assert clock_labels(page, path, dashboard) == expected_clock_labels(
            path, dashboard, expected["final"]
        )


@pytest.mark.cross_browser
@pytest.mark.parametrize(
    "path",
    [
        pytest.param("", id="analog"),
        pytest.param("/digital/", id="digital"),
    ],
)
def test_target_timezone_offset_follows_clock_set_backward(
    page: Page, app_url: str, path: str
) -> None:
    open_page(
        page,
        app_url,
        {"tz": "America/Denver"},
        path=path,
        fixed_time="2026-03-08T09:00:01Z",
    )
    if path:
        assert single_digital_state(page)["text"] == "03:00:01"
    else:
        initial = single_analog_state(page)
        assert initial["hour"] == "rotate(90deg)"
        assert initial["label"] == "The time is 03:00"

    update_after_time_change(page, path, "2026-03-08T08:59:30Z")

    if path:
        assert single_digital_state(page)["text"] == "01:59:30"
    else:
        wait_for_analog_minute_hands(page, False, "rotate(357deg)")
        assert single_analog_state(page) == {
            "hour": "rotate(59.5deg)",
            "minute": "rotate(357deg)",
            "label": "The time is 01:59",
        }


TZ_QUERY_CASES = [
    pytest.param("Etc/GMT+7", "Etc/GMT+7", [("", "05:00:00")], id="raw-plus-in-name"),
    pytest.param("+02:00", "+02:00", [("", "14:00:00")], id="raw-plus-offset"),
    pytest.param(
        "%20America/Phoenix%20",
        "America/Phoenix",
        [("", "05:00:00")],
        id="padded-whitespace",
    ),
    pytest.param(
        "UTC,%20America/Phoenix,Etc/GMT+7,Etc/GMT%2B8,-07:00",
        None,
        [
            ("UTC", "12:00:00"),
            ("Phoenix", "05:00:00"),
            ("GMT+7", "05:00:00"),
            ("GMT+8", "04:00:00"),
            ("-07:00", "05:00:00"),
        ],
        id="dashboard-normalized-and-offsets",
    ),
    pytest.param(
        "America/New%20York", None, [("", "15:00:00")], id="inner-space-still-invalid"
    ),
    pytest.param("02:00", None, [("", "15:00:00")], id="unsigned-offset-still-invalid"),
]


def expected_tz_query_title(path: str, zone: str | None, dashboard: bool) -> str:
    if dashboard:
        return "clocksimulator.com - Digital Dashboard" if path else "clocksimulator.com - Dashboard"
    if zone is None:
        kind = "Digital" if path else "Analog"
        return "Fullscreen Online " + kind + " Clock | Clocksimulator.com"
    return "clocksimulator.com - " + ("Digital - " if path else "") + zone


@pytest.mark.cross_browser
@pytest.mark.parametrize(
    "path",
    [
        pytest.param("", id="analog"),
        pytest.param("/digital/", id="digital"),
    ],
)
@pytest.mark.parametrize(("raw_query", "zone", "entries"), TZ_QUERY_CASES)
def test_tz_query_whitespace_and_plus_handling(
    helsinki_page: Page,
    app_url: str,
    path: str,
    raw_query: str,
    zone: str | None,
    entries: list[tuple[str, str]],
) -> None:
    dashboard = len(entries) > 1
    install_test_clock(helsinki_page, "2026-07-15T12:00:00Z")
    seed_local_storage(helsinki_page, app_url)
    navigate_clock_page(
        helsinki_page,
        app_url + (path or "/") + "?tz=" + raw_query,
        len(entries),
    )
    assert clock_labels(helsinki_page, path, dashboard) == [
        (name + ": " if name else "The time is ") + (value if path else value[:5])
        for name, value in entries
    ]
    assert helsinki_page.title() == expected_tz_query_title(path, zone, dashboard)


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("", id="analog"),
        pytest.param("/digital/", id="digital"),
    ],
)
def test_timezone_offset_recalculated_when_utc_minute_changes(
    page: Page, app_url: str, path: str
) -> None:
    page.add_init_script("""
        window.__offsetFormatToPartsCalls = 0;
        const originalFormatToParts = Intl.DateTimeFormat.prototype.formatToParts;
        Intl.DateTimeFormat.prototype.formatToParts = function () {
            window.__offsetFormatToPartsCalls += 1;
            return originalFormatToParts.apply(this, arguments);
        };
    """)
    open_page(
        page,
        app_url,
        {"tz": "UTC,America/New_York", "embed": "true"},
        path=path,
        fixed_time="2026-02-01T12:00:30Z",
    )
    initial_calls = page.evaluate("() => window.__offsetFormatToPartsCalls")
    assert initial_calls >= 2
    if not path:
        page.evaluate("""() => new Promise(resolve => {
            let frames = 0;
            function nextFrame() {
                frames += 1;
                if (frames === 12) {
                    resolve();
                    return;
                }
                requestAnimationFrame(nextFrame);
            }
            requestAnimationFrame(nextFrame);
        })""")
        assert page.evaluate("() => window.__offsetFormatToPartsCalls") == initial_calls
    update_after_time_change(page, path, "2026-02-01T12:00:59Z")
    if path:
        assert digital_dashboard_times(page) == ["12:00:59", "07:00:59"]
    else:
        page.wait_for_function("""() => Array.from(
            document.querySelectorAll('.clock-grid .second-hand')
        ).every(hand => hand.style.getPropertyValue('--second-angle') === '354deg')""")
    assert page.evaluate("() => window.__offsetFormatToPartsCalls") == initial_calls
    update_after_time_change(page, path, "2026-02-01T12:01:00Z")
    page.wait_for_function(
        "expected => window.__offsetFormatToPartsCalls >= expected",
        arg=initial_calls + 2,
    )
    assert page.evaluate("() => window.__offsetFormatToPartsCalls") == initial_calls + 2


@pytest.mark.cross_browser
def test_analog_single_negative_half_hour_offset(page: Page, app_url: str) -> None:
    open_page(
        page,
        app_url,
        {"tz": "America/St_Johns"},
        fixed_time="2026-01-01T12:00:00Z",
    )
    assert single_analog_state(page) == {
        "hour": "rotate(255deg)",
        "minute": "rotate(180deg)",
        "label": "The time is 08:30",
    }
    assert page.title() == "clocksimulator.com - America/St_Johns"


@pytest.mark.cross_browser
def test_digital_dashboard_dateline_and_fractional_offset_matrix(
    page: Page, app_url: str
) -> None:
    open_page(
        page,
        app_url,
        {"tz": "Pacific/Kiritimati,Pacific/Pago_Pago,Australia/Lord_Howe"},
        path="/digital/",
        fixed_time="2026-01-01T12:00:00Z",
    )
    assert digital_dashboard_state(page) == [
        {"text": "02:00:00", "datetime": "02:00:00", "label": "Kiritimati: 02:00:00"},
        {"text": "01:00:00", "datetime": "01:00:00", "label": "Pago Pago: 01:00:00"},
        {"text": "23:00:00", "datetime": "23:00:00", "label": "Lord Howe: 23:00:00"},
    ]


@pytest.mark.cross_browser
def test_lord_howe_thirty_minute_dst_change_without_reload(
    page: Page, app_url: str
) -> None:
    open_page(
        page,
        app_url,
        {"tz": "Australia/Lord_Howe"},
        path="/digital/",
        fixed_time="2026-04-04T14:59:00Z",
    )
    assert single_digital_state(page) == {
        "text": "01:59:00",
        "datetime": "01:59:00",
        "label": "The time is 01:59:00",
    }
    update_after_time_change(page, "/digital/", "2026-04-04T15:00:01Z")
    assert single_digital_state(page) == {
        "text": "01:30:01",
        "datetime": "01:30:01",
        "label": "The time is 01:30:01",
    }


def assert_icon_pair(entry: dict[str, object], expected_state: str) -> None:
    assert entry["sunVisible"] is (expected_state == "day")
    assert entry["moonVisible"] is (expected_state == "night")
    assert int(bool(entry["sunVisible"])) + int(bool(entry["moonVisible"])) == 1


@pytest.mark.cross_browser
@pytest.mark.parametrize(
    ("path", "dashboard"),
    [
        pytest.param("", False, id="analog-single"),
        pytest.param("", True, id="analog-dashboard"),
        pytest.param("/digital/", False, id="digital-single"),
        pytest.param("/digital/", True, id="digital-dashboard"),
    ],
)
def test_daynight_boundaries_and_transitions_for_every_render_path(
    page: Page,
    app_url: str,
    path: str,
    dashboard: bool,
) -> None:
    steps = [
        ("2026-01-01T05:59:59Z", "05:59:59", "night", "14:59:59", "day"),
        ("2026-01-01T06:00:00Z", "06:00:00", "day", "15:00:00", "day"),
        ("2026-01-01T17:59:59Z", "17:59:59", "day", "02:59:59", "night"),
        ("2026-01-01T18:00:00Z", "18:00:00", "night", "03:00:00", "night"),
    ]
    params = {"tz": "UTC,Asia/Tokyo" if dashboard else "UTC", "daynight": "show"}
    open_page(page, app_url, params, path=path, fixed_time=steps[0][0])
    initial_url = page.url

    for index, (timestamp, utc_time, utc_state, tokyo_time, tokyo_state) in enumerate(steps):
        if index > 0:
            update_after_time_change(page, path, timestamp)
            assert page.url == initial_url
        if path:
            entries = digital_daynight_state(page, dashboard)
            expected_entries = [(utc_time, utc_state)]
            if dashboard:
                expected_entries.append((tokyo_time, tokyo_state))
            assert len(entries) == len(expected_entries)
            for entry, (expected_time, expected_state) in zip(entries, expected_entries):
                assert entry["time"] == expected_time
                assert entry["state"] == expected_state
                assert entry["visible"] is True
                assert entry["ariaHidden"] == "true"
                assert_icon_pair(entry, expected_state)
        else:
            expected_label = "UTC: " + utc_time[:5] if dashboard else "The time is " + utc_time[:5]
            page.wait_for_function(
                """([selector, expected]) => {
                    const el = document.querySelector(selector);
                    return el && el.getAttribute('aria-label') === expected;
                }""",
                arg=[".clock-grid .clock-cell svg" if dashboard else "#clock", expected_label],
            )
            entries = analog_daynight_state(page, dashboard)
            expected_entries = [(expected_label, utc_state)]
            if dashboard:
                expected_entries.append(("Tokyo: " + tokyo_time[:5], tokyo_state))
            assert len(entries) == len(expected_entries)
            for entry, (label, expected_state) in zip(entries, expected_entries):
                assert entry["label"] == label
                assert entry["sunAriaHidden"] == "true"
                assert entry["moonAriaHidden"] == "true"
                assert_icon_pair(entry, expected_state)


@pytest.mark.cross_browser
@pytest.mark.parametrize(
    ("path", "dashboard"),
    [
        pytest.param("", True, id="analog-dashboard"),
        pytest.param("/digital/", False, id="digital-single"),
    ],
)
def test_daynight_absent_has_no_visible_indicator(
    page: Page, app_url: str, path: str, dashboard: bool
) -> None:
    params = {"tz": "UTC,Asia/Tokyo" if dashboard else "UTC"}
    open_page(
        page,
        app_url,
        params,
        path=path,
        fixed_time="2026-01-01T12:00:00Z",
    )
    if path:
        entries = digital_daynight_state(page, dashboard)
        assert len(entries) == (2 if dashboard else 1)
        assert all(entry["visible"] is False for entry in entries)
        assert all(entry["state"] is None for entry in entries)
    else:
        entries = analog_daynight_state(page, dashboard)
        assert len(entries) == (2 if dashboard else 1)
        assert all(entry["sunVisible"] is False for entry in entries)
        assert all(entry["moonVisible"] is False for entry in entries)
