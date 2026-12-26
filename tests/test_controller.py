import struct
import unittest
from unittest.mock import patch

from launcher.controller import (ControllerMapper, INPUT_EVENT, InputEvent, InputMux, TrimuiInput,
                                 find_controller_event)
from launcher.ui import Frame


class TestController(unittest.TestCase):
    def test_sdl_buttons_keep_shoulders_and_guide_distinct(self):
        mapper = ControllerMapper.from_file()
        self.assertEqual(mapper.action_for_button(9), "tabL")
        self.assertEqual(mapper.action_for_button(10), "tabR")
        self.assertEqual(mapper.action_for_button(5), "quit")
        self.assertEqual(mapper.action_for_button(4, raw=True), "tabL")

    def test_hat_has_priority_and_repeats(self):
        mapper = ControllerMapper.from_file()
        direction = mapper.hat_direction(-1, -1)
        self.assertEqual(mapper.poll_stick(1, 0, 100, direction)[0].action, "up")
        self.assertEqual(mapper.poll_stick(1, 0, 200, direction), [])
        self.assertEqual(mapper.poll_stick(1, 0, 500, direction)[0].kind, "repeat")
        self.assertEqual(mapper.poll_stick(1, 0, 520)[0].action, "right")

    def test_evdev_discovery_reads_handlers_from_same_device(self):
        devices = ('N: Name="Power Button"\nH: Handlers=kbd event3\n\n'
                   'N: Name="TRIMUI Smart Pro Controller"\n'
                   'P: Phys=input0\nH: Handlers=event7 js0\n')
        with patch("launcher.controller.Path.read_text", return_value=devices):
            self.assertEqual(find_controller_event(), "/dev/input/event7")

    def test_calibrated_axis_and_menu_button(self):
        def event(kind, code, value):
            return INPUT_EVENT.pack(0, 0, kind, code, value)

        data = (event(3, 1, 230) + event(0, 0, 0)
                + event(1, 316, 1) + event(1, 316, 2))
        with (patch("launcher.controller.os.open", return_value=3),
              patch("launcher.controller.os.read", return_value=data),
              patch("launcher.controller.os.close"),
              patch("fcntl.ioctl",
                    side_effect=lambda fd, req, data: (
                        struct.pack("@6i", 128, 0, 255, 0, 0, 0)
                        if (req & 0xFF) in (0x40, 0x41)
                        else struct.pack("@6i", 0, -1, 1, 0, 0, 0)))):
            controller = TrimuiInput("/dev/input/event7", ControllerMapper.from_file())
            try:
                self.assertEqual([e.action for e in controller.poll(100)], ["up", "quit"])
            finally:
                controller.close()

    def test_gamepad_discovery_prefers_node_with_joystick_handler(self):
        devices = ('N: Name="TRIMUI Controller Hotkeys"\nH: Handlers=kbd event2\n\n'
                   'N: Name="Trimui Smart Pro Gamepad"\nH: Handlers=event7 js0\n')
        with patch("launcher.controller.Path.read_text", return_value=devices):
            self.assertEqual(find_controller_event(), "/dev/input/event7")

    def test_silent_evdev_does_not_block_sdl_and_duplicate_is_suppressed(self):
        mux = InputMux()
        down = InputEvent("down")
        self.assertEqual(list(mux.events([], 100, "evdev")), [])
        self.assertEqual(list(mux.events([down], 100, "sdl")), [down])
        self.assertEqual(list(mux.events([down], 120, "evdev")), [])
        self.assertEqual(list(mux.events([down], 450, "evdev")), [down])

    def test_evdev_digital_dpad_works(self):
        pad = TrimuiInput.__new__(TrimuiInput)
        pad.mapper = ControllerMapper.from_file()
        pad.config, pad.fd, pad.dpad = {}, 3, set()
        pad.x, pad.y, pad.hx, pad.hy = 0, 1, 16, 17
        pad.axes = dict.fromkeys((0, 1, 16, 17), 0)
        pad.ranges = dict.fromkeys(pad.axes, (-1, 1))
        press = INPUT_EVENT.pack(0, 0, 1, 545, 1) + INPUT_EVENT.pack(0, 0, 0, 0, 0)
        with patch("launcher.controller.os.read", return_value=press):
            self.assertEqual([event.action for event in pad.poll(100)], ["down"])

    def test_long_menu_keeps_selected_row_visible(self):
        rows = [f"instance {index}" for index in range(25)]
        frame = Frame("Home", ["Home"], 0, rows, 22, "")
        visible = dict(frame.visible_rows(120))
        self.assertLess(len(visible), len(rows))
        self.assertEqual(visible[22], rows[22])
