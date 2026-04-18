"""Textual TUI for live MCU interaction."""

from __future__ import annotations

import shlex
import time
from pathlib import Path

from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Footer, Header, Input, RichLog, Static

from levoit_mcu_lab.capture.session_log import SessionLogWriter
from levoit_mcu_lab.config import DEFAULT_PENDING_ACK_TIMEOUT_SECONDS
from levoit_mcu_lab.control import ControlParseError, parse_control_tokens
from levoit_mcu_lab.engine.events import Direction, EngineEvent, EventKind
from levoit_mcu_lab.engine.policies import AckPolicy, SessionMode
from levoit_mcu_lab.engine.session import SessionEngine
from levoit_mcu_lab.protocol.commands import build_query_status
from levoit_mcu_lab.protocol.pretty import (
    event_display_signature,
    event_has_unknown_decode,
    format_event_detail,
    format_event_line,
    format_status_blob,
)
from levoit_mcu_lab.transport.serial_port import SerialPortConfig, SerialPortEndpoint


class MarkerScreen(ModalScreen[str | None]):
    """Modal prompt for injecting manual log markers."""

    CSS = """
    MarkerScreen {
        align: center middle;
    }

    #marker-dialog {
        width: 72;
        height: auto;
        padding: 1 2;
        background: $surface;
        border: thick $accent;
    }

    #marker-input {
        margin-top: 1;
    }
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def compose(self) -> ComposeResult:
        with Container(id="marker-dialog"):
            yield Static("Enter log marker text and press Enter.")
            yield Input(placeholder="starting to hold WiFi button", id="marker-input")

    def on_mount(self) -> None:
        self.query_one("#marker-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "marker-input":
            return
        self.dismiss(event.value.strip() or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class McuLabApp(App[None]):
    """Simple live UI for serial traffic and typed commands."""

    CSS = """
    #body {
        height: 1fr;
    }

    #traffic {
        width: 2fr;
        border: solid green;
    }

    #sidebar {
        width: 1fr;
    }

    #poll-panel, #details, #state, #help {
        border: solid $accent;
    }

    #poll-panel {
        height: auto;
    }

    #details, #state, #help {
        height: 1fr;
    }

    #command {
        dock: bottom;
    }
    """

    BINDINGS = [
        ("q", "quit", "Quit"),
        ("f5", "query_status", "Query Status"),
        ("p", "toggle_polling", "Toggle Polling"),
        ("r", "cycle_raw_packet_display", "Raw Bytes"),
        ("s", "toggle_silent_mode", "Silent"),
        ("t", "add_marker", "Add Marker"),
    ]

    def __init__(
        self,
        *,
        port: str,
        baud_rate: int,
        capture_path: Path | None = None,
        auto_ack: bool = True,
        poll_seconds: float = 1.0,
    ) -> None:
        super().__init__()
        self._capture_writer = SessionLogWriter(capture_path)
        self._poll_seconds = max(0.0, poll_seconds)
        self._last_enabled_poll_seconds = (
            self._poll_seconds if self._poll_seconds > 0 else 1.0
        )
        self._pending_ack_timeout_seconds = DEFAULT_PENDING_ACK_TIMEOUT_SECONDS
        self._silent_mode = False
        self._raw_packet_display_mode = "auto"
        self._seen_event_signatures: set[tuple[object, ...]] = set()
        self._poll_timer: Timer | None = None
        self._engine = SessionEngine(
            mode=SessionMode.DIRECT,
            ack_policy=AckPolicy.AUTO_SUCCESS if auto_ack else AckPolicy.OFF,
            event_sink=self._handle_event,
            capture_writer=self._capture_writer,
        )
        self._endpoint = SerialPortEndpoint(
            SerialPortConfig(port=port, baud_rate=baud_rate),
            on_bytes=self._dispatch_incoming_bytes,
            on_error=lambda exc: self.call_from_thread(self._report_error, exc),
        )
        self._engine.set_write_bytes(self._endpoint.write)
        self._connection_summary = (
            f"port={port} baud={baud_rate} auto_ack={auto_ack} "
            f"poll_seconds={self._poll_seconds} log={self._capture_writer.path}"
        )

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="body"):
            yield RichLog(id="traffic", wrap=False, markup=False)
            with Vertical(id="sidebar"):
                yield Static(self._poll_status_text(), id="poll-panel")
                yield Input(
                    value=self._format_poll_seconds(self._poll_seconds),
                    placeholder="Poll seconds, 0 disables",
                    id="poll-seconds",
                )
                yield Static("No event selected yet.", id="details")
                yield Static("No status parsed yet.", id="state")
                yield Static(self._command_help(), id="help")
        yield Input(
            placeholder=(
                "Enter command: query-status | power on | display off | mist "
                "high | target 55 | auto 55 on"
            ),
            id="command",
        )
        yield Footer()

    def on_mount(self) -> None:
        self._endpoint.open()
        self._record_external_event(
            EngineEvent(
                timestamp=time.time(),
                direction=Direction.INFO,
                kind=EventKind.SERIAL,
                message=self._connection_summary,
            )
        )
        self._poll_status_if_idle()
        self._configure_poll_timer()

    def on_unmount(self) -> None:
        if self._poll_timer is not None:
            self._poll_timer.stop()
        self._endpoint.close()
        self._capture_writer.close()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "poll-seconds":
            self._apply_poll_seconds(event.value.strip())
            return
        if event.input.id != "command":
            return

        command = event.value.strip()
        event.input.value = ""
        if not command:
            return
        if command == "help":
            self.query_one("#details", Static).update(self._command_help())
            return
        try:
            parsed = parse_control_tokens(shlex.split(command))
        except (ControlParseError, ValueError) as exc:
            self._report_error(exc)
            return
        if self._silent_mode:
            self._record_external_event(
                EngineEvent(
                    timestamp=time.time(),
                    direction=Direction.INFO,
                    kind=EventKind.SERIAL,
                    message=f"silent mode active; command not sent: {command}",
                )
            )
            return
        self._engine.send_command(parsed.spec)

    def action_query_status(self) -> None:
        if self._silent_mode:
            self._record_external_event(
                EngineEvent(
                    timestamp=time.time(),
                    direction=Direction.INFO,
                    kind=EventKind.SERIAL,
                    message="silent mode active; query status not sent",
                )
            )
            return
        self._engine.send_command(build_query_status())

    def action_toggle_polling(self) -> None:
        if self._poll_seconds > 0:
            self._apply_poll_seconds("0", report_message=True)
            return
        self._apply_poll_seconds(
            self._format_poll_seconds(self._last_enabled_poll_seconds),
            report_message=True,
        )

    def action_add_marker(self) -> None:
        self.push_screen(MarkerScreen(), self._handle_marker_result)

    def action_toggle_silent_mode(self) -> None:
        self._set_silent_mode(not self._silent_mode)

    def action_cycle_raw_packet_display(self) -> None:
        next_mode = {
            "auto": "always",
            "always": "never",
            "never": "auto",
        }[self._raw_packet_display_mode]
        self._raw_packet_display_mode = next_mode
        self._refresh_poll_widgets()
        self._record_external_event(
            EngineEvent(
                timestamp=time.time(),
                direction=Direction.INFO,
                kind=EventKind.SERIAL,
                message=f"raw bytes display {self._raw_packet_display_label()}",
            )
        )

    def _poll_status_if_idle(self) -> None:
        if self._silent_mode:
            return
        self._engine.expire_stale_pending(max_age=self._pending_ack_timeout_seconds)
        if self._poll_seconds <= 0 or self._engine.has_pending_tx:
            return
        self.action_query_status()

    def _configure_poll_timer(self) -> None:
        if self._poll_timer is not None:
            self._poll_timer.stop()
            self._poll_timer = None
        if self._poll_seconds > 0:
            self._poll_timer = self.set_interval(
                self._poll_seconds,
                self._poll_status_if_idle,
            )
        self._refresh_poll_widgets()

    def _dispatch_incoming_bytes(self, data: bytes) -> None:
        self.call_from_thread(self._consume_incoming_bytes, data)

    def _consume_incoming_bytes(self, data: bytes) -> None:
        self._engine.process_incoming_bytes(data)

    def _handle_event(self, event: EngineEvent) -> None:
        include_raw = self._should_include_raw_bytes(event)
        traffic = self.query_one("#traffic", RichLog)
        traffic.write(format_event_line(event, include_raw=include_raw))
        self.query_one("#details", Static).update(
            format_event_detail(event, include_raw=include_raw)
        )
        if event.status_blob is not None:
            self.query_one("#state", Static).update(
                format_status_blob(event.status_blob)
            )
        self._seen_event_signatures.add(event_display_signature(event))

    def _record_external_event(self, event: EngineEvent) -> None:
        self._capture_writer.write_event(event)
        self._handle_event(event)

    def _set_silent_mode(self, silent: bool) -> None:
        if self._silent_mode == silent:
            return
        self._silent_mode = silent
        self._engine.set_silent(silent)
        self._refresh_poll_widgets()
        self._record_external_event(
            EngineEvent(
                timestamp=time.time(),
                direction=Direction.INFO,
                kind=EventKind.SERIAL,
                message=(
                    "silent mode enabled "
                    "(listen-only; no polling, commands, or auto-ack)"
                    if silent
                    else "silent mode disabled"
                ),
            )
        )

    def _handle_marker_result(self, message: str | None) -> None:
        if not message:
            return
        self._record_external_event(
            EngineEvent(
                timestamp=time.time(),
                direction=Direction.INFO,
                kind=EventKind.MARKER,
                message=message,
            )
        )

    def _report_error(self, exc: Exception) -> None:
        self._record_external_event(
            EngineEvent(
                timestamp=time.time(),
                direction=Direction.ERROR,
                kind=EventKind.SERIAL,
                message=str(exc),
            )
        )

    def _apply_poll_seconds(
        self,
        value: str,
        *,
        report_message: bool = False,
    ) -> None:
        previous_poll_seconds = self._poll_seconds
        try:
            poll_seconds = float(value)
        except ValueError:
            self._report_error(ValueError(f"invalid poll interval: {value!r}"))
            self._refresh_poll_widgets()
            return

        if poll_seconds < 0:
            self._report_error(ValueError("poll interval must be >= 0"))
            self._refresh_poll_widgets()
            return

        self._poll_seconds = poll_seconds
        if poll_seconds > 0:
            self._last_enabled_poll_seconds = poll_seconds
        self._configure_poll_timer()

        if report_message:
            poll_message = (
                "disabled" if poll_seconds == 0 else f"every {poll_seconds:g}s"
            )
            self._record_external_event(
                EngineEvent(
                    timestamp=time.time(),
                    direction=Direction.INFO,
                    kind=EventKind.SERIAL,
                    message=f"polling {poll_message}",
                )
            )
        if previous_poll_seconds == 0 and poll_seconds > 0:
            self._poll_status_if_idle()

    def _refresh_poll_widgets(self) -> None:
        self.query_one("#poll-panel", Static).update(self._poll_status_text())
        self.query_one("#poll-seconds", Input).value = self._format_poll_seconds(
            self._poll_seconds
        )

    def _poll_status_text(self) -> str:
        if self._poll_seconds <= 0:
            polling = "Polling: off (press 'p' to enable)"
        else:
            polling = f"Polling: every {self._poll_seconds:g}s (press 'p' to disable)"
        if self._silent_mode:
            polling = f"{polling} [suppressed by silent mode]"
        return (
            f"{polling}\n"
            f"Silent: {'on' if self._silent_mode else 'off'} "
            "(press 's' to toggle)\n"
            f"Raw bytes: {self._raw_packet_display_label()} (press 'r' to cycle)"
        )

    def _raw_packet_display_label(self) -> str:
        return {
            "auto": "auto: new/unknown only",
            "always": "always",
            "never": "never",
        }[self._raw_packet_display_mode]

    def _should_include_raw_bytes(self, event: EngineEvent) -> bool:
        if self._raw_packet_display_mode == "always":
            return True
        if self._raw_packet_display_mode == "never":
            return False
        if event_has_unknown_decode(event):
            return True
        return event_display_signature(event) not in self._seen_event_signatures

    @staticmethod
    def _format_poll_seconds(value: float) -> str:
        if value == 0:
            return "0"
        return f"{value:g}"

    @staticmethod
    def _command_help() -> str:
        return "\n".join(
            [
                "Commands:",
                "  query-status",
                "  power on|off",
                "  display on|off",
                "  mist low|medium|high",
                "  manual-level <1..9>",
                "  target <30..80>",
                "  auto <30..80> on|off",
                "  wifi-led <mode> <param2> <param3> <param4>",
                "  reboot [reason]",
                "UI:",
                "  p toggles polling on/off",
                "  r cycles raw bytes display: auto, always, never",
                "  s toggles silent listen-only mode",
                "  t inserts a manual log marker",
                "  poll-seconds input updates interval, 0 disables polling",
                "CLI option: --poll-seconds <seconds>",
                "  help",
            ]
        )
