#!/usr/bin/env python3
"""RX failure cases:
RX1 exempt UI_status2 at 2 Hz keeps safety_rx_checks_invalid true.
RX2 a non-exempt message configured below 10 Hz leaves RX checks valid.
Stock AP (xpilot EAP plugin) failure cases:
SA1 with TeslaSafetyFlagsSP.STOCK_AP a stock 0x488/0x2B9/0x27D frame from the AP ECU is not forwarded
    (stock Autosteer, TACC or EAC would stop), with or without openpilot longitudinal.
SA2 with STOCK_AP openpilot can still send 0x488/0x2B9/0x27D while controls are allowed.
SA3 without STOCK_AP stock 0x488 is forwarded while stock LKAS is off (the flag leaks into the default mode).
"""
import random
import unittest
import numpy as np

from opendbc.car.lateral import get_max_angle_delta_vm, get_max_angle_vm
from opendbc.car.tesla.teslacan import get_steer_ctrl_type
from opendbc.car.tesla.values import CarControllerParams, TeslaSafetyFlags, TeslaFlags, CANBUS
from opendbc.car.tesla.carcontroller import get_safety_CP
from opendbc.car.structs import CarParams
from opendbc.car.vehicle_model import VehicleModel
from opendbc.can import CANDefine
import opendbc.safety.tests.common as common
from opendbc.safety.tests.libsafety import libsafety_py
from opendbc.safety.tests.common import CANPackerSafety, MAX_SPEED_DELTA, MAX_WRONG_COUNTERS, away_round, round_speed

from opendbc.sunnypilot.car.tesla.values import TeslaSafetyFlagsSP


MSG_DAS_steeringControl = 0x488
MSG_APS_eacMonitor = 0x27d
MSG_DAS_Control = 0x2b9
def round_angle(apply_angle, can_offset=0):
  apply_angle_can = (apply_angle + 1638.35) / 0.1 + can_offset
  # 0.49999_ == 0.5
  rnd_offset = 1e-5 if apply_angle >= 0 else -1e-5
  return away_round(apply_angle_can + rnd_offset) * 0.1 - 1638.35
class TestTeslaSafetyBase(common.CarSafetyTest, common.AngleSteeringSafetyTest, common.LongitudinalAccelSafetyTest):

  DBC = "tesla_model3_party"
  SAFETY_MODEL = CarParams.SafetyModel.tesla

  RELAY_MALFUNCTION_ADDRS = {0: (MSG_DAS_steeringControl, MSG_APS_eacMonitor)}
  FWD_BLACKLISTED_ADDRS = {2: [MSG_DAS_steeringControl, MSG_APS_eacMonitor]}
  TX_MSGS = [[MSG_DAS_steeringControl, 0], [MSG_APS_eacMonitor, 0], [MSG_DAS_Control, 0]]

  STANDSTILL_THRESHOLD = 0.1
  GAS_PRESSED_THRESHOLD = 3

  # Angle control limits
  STEER_ANGLE_MAX = 360  # deg
  DEG_TO_CAN = 10

  # Tesla uses get_max_angle_delta_vm and get_max_angle_vm for real lateral accel and jerk limits
  # TODO: integrate this into AngleSteeringSafetyTest
  ANGLE_RATE_BP = None
  ANGLE_RATE_UP = None
  ANGLE_RATE_DOWN = None

  # Real time limits
  LATERAL_FREQUENCY = 50  # Hz

  # Long control limits
  MAX_ACCEL = 2.0
  MIN_ACCEL = -3.48
  INACTIVE_ACCEL = 0.0

  cnt_angle_cmd = 0

  def _get_steer_cmd_angle_max(self, speed):
    return get_max_angle_vm(max(speed, 1), self.VM, CarControllerParams)

  def test_fwd_hook(self):
    # The blacklist describes OP ownership; disengaged OEM passthrough is AP1.
    self.safety.set_controls_allowed(True)
    super().test_fwd_hook()

  def setUp(self):
    super().setUp()
    self.VM = VehicleModel(get_safety_CP())
    self.define = CANDefine(self.DBC)
    self.acc_states = {d: v for v, d in self.define.dv["DAS_control"]["DAS_accState"].items()}
    self.autopark_states = {d: v for v, d in self.define.dv["DI_state"]["DI_autoparkState"].items()}
    self.active_autopark_states = [self.autopark_states[s] for s in ('STARTED', 'ACTIVE', 'COMPLETE', 'PAUSED', 'RESUMED', 'SELFPARK_STARTED')]

    self.steer_control_types = {d: v for v, d in self.define.dv["DAS_steeringControl"]["DAS_steeringControlType"].items()}

  def _angle_cmd_msg(self, angle: float, state: bool | int, increment_timer: bool = True, bus: int = 0):
    # If FSD 14, translate steer control type to new flipped definition
    if self.safety.get_current_safety_param() & TeslaSafetyFlags.FSD_14:
      state = get_steer_ctrl_type(TeslaFlags.FSD_14, int(state))

    values = {"DAS_steeringAngleRequest": angle, "DAS_steeringControlType": int(state)}
    if increment_timer:
      self.safety.set_timer(self.cnt_angle_cmd * int(1e6 / self.LATERAL_FREQUENCY))
      self.__class__.cnt_angle_cmd += 1
    return self.packer.make_can_msg_safety("DAS_steeringControl", bus, values)

  def _angle_meas_msg(self, angle: float, hands_on_level: int = 0, eac_status: int = 1, eac_error_code: int = 0):
    values = {"EPAS3S_internalSAS": angle, "EPAS3S_handsOnLevel": hands_on_level,
              "EPAS3S_eacStatus": eac_status, "EPAS3S_eacErrorCode": eac_error_code}
    return self.packer.make_can_msg_safety("EPAS3S_sysStatus", 0, values)

  def _user_brake_msg(self, brake, quality_flag: bool = True):
    values = {"ESP_driverBrakeApply": 2 if brake else 1}
    if not quality_flag:
      values["ESP_driverBrakeApply"] = random.choice((0, 3))  # NotInit_orOff, Faulty_SNA
    return self.packer.make_can_msg_safety("ESP_status", 0, values)

  def _speed_msg(self, speed):
    values = {"DI_vehicleSpeed": speed * 3.6}
    return self.packer.make_can_msg_safety("DI_speed", 0, values)

  def _speed_msg_2(self, speed, quality_flag=True):
    values = {"ESP_vehicleSpeed": speed * 3.6, "ESP_wheelSpeedsQF": quality_flag}
    return self.packer.make_can_msg_safety("ESP_B", 0, values)

  def _vehicle_moving_msg(self, speed: float, quality_flag=True):
    values = {"ESP_vehicleStandstillSts": 1 if speed <= self.STANDSTILL_THRESHOLD else 0,
              "ESP_wheelSpeedsQF": quality_flag}
    return self.packer.make_can_msg_safety("ESP_B", 0, values)

  def _user_gas_msg(self, gas):
    values = {"DI_accelPedalPos": gas}
    return self.packer.make_can_msg_safety("DI_systemStatus", 0, values)

  def _pcm_status_msg(self, enable, autopark_state=0):
    values = {
      "DI_cruiseState": 2 if enable else 0,
      "DI_autoparkState": autopark_state,
    }
    return self.packer.make_can_msg_safety("DI_state", 0, values)

  def _long_control_msg(self, set_speed, acc_state=0, jerk_limits=(0, 0), accel_limits=(0, 0), aeb_event=0, bus=0):
    values = {
      "DAS_setSpeed": set_speed,
      "DAS_accState": acc_state,
      "DAS_aebEvent": aeb_event,
      "DAS_jerkMin": jerk_limits[0],
      "DAS_jerkMax": jerk_limits[1],
      "DAS_accelMin": accel_limits[0],
      "DAS_accelMax": accel_limits[1],
    }
    return self.packer.make_can_msg_safety("DAS_control", bus, values)

  def _accel_msg(self, accel: float):
    # For common.LongitudinalAccelSafetyTest
    return self._long_control_msg(10, accel_limits=(accel, max(accel, 0)))

  def test_rx_hook(self):
    # counter check
    for msg_type in ("angle", "long", "speed", "speed_2"):
      # send multiple times to verify counter checks
      for i in range(10):
        if msg_type == "angle":
          msg = self._angle_cmd_msg(0, True, bus=2)
        elif msg_type == "long":
          msg = self._long_control_msg(0, bus=2)
        elif msg_type == "speed":
          msg = self._speed_msg(0)
        elif msg_type == "speed_2":
          msg = self._speed_msg_2(0)

        should_rx = i >= 5
        if not should_rx:
          # mess with checksums
          if msg_type == "angle":
            msg[0].data[3] = 0
          elif msg_type == "long":
            msg[0].data[7] = 0
          elif msg_type == "speed":
            msg[0].data[0] = 0
          elif msg_type == "speed_2":
            msg[0].data[7] = 0

        self.safety.set_controls_allowed(True)
        self.assertEqual(should_rx, self._rx(msg))
        self.assertEqual(should_rx, self.safety.get_controls_allowed())

      # Send static counters
      for i in range(MAX_WRONG_COUNTERS + 1):
        should_rx = i + 1 < MAX_WRONG_COUNTERS
        self.assertEqual(should_rx, self._rx(msg))
        self.assertEqual(should_rx, self.safety.get_controls_allowed())

  def test_vehicle_speed_measurements(self):
    # OVERRIDDEN: 79.1667 is the max speed in m/s
    self._common_measurement_test(self._speed_msg, 0, 285 / 3.6, 1,
                                  self.safety.get_vehicle_speed_min, self.safety.get_vehicle_speed_max)

  def test_rx_hook_speed_mismatch(self):
    # TODO: overridden because of custom rounding
    # Tesla relies on speed for lateral limits close to ISO 11270, so it checks two sources
    for speed in np.arange(0, 40, 0.5):
      # match signal rounding on CAN
      speed = away_round(speed / 0.08 * 3.6) * 0.08 / 3.6
      for speed_delta in np.arange(-5, 5, 0.1):
        speed_2 = max(speed + speed_delta, 0)
        speed_2 = away_round(speed_2 * 2 * 3.6) / 2 / 3.6

        # Set controls allowed in between rx since first message can reset it
        self.assertTrue(self._rx(self._speed_msg(speed)))
        self.safety.set_controls_allowed(True)
        self.assertTrue(self._rx(self._speed_msg_2(speed_2)))

        within_delta = abs(speed - speed_2) <= MAX_SPEED_DELTA
        self.assertEqual(self.safety.get_controls_allowed(), within_delta)

    # Test ESP_B quality flag
    for quality_flag in (True, False):
      self.safety.set_controls_allowed(True)
      self.assertTrue(self._rx(self._speed_msg(0)))
      self.assertEqual(quality_flag, self._rx(self._speed_msg_2(0, quality_flag=quality_flag)))
      self.assertEqual(quality_flag, self.safety.get_controls_allowed())

  def test_user_brake_quality_flag(self):
    for quality_flag in (True, False):
      msg = self._user_brake_msg(True, quality_flag=quality_flag)
      self.assertEqual(quality_flag, self._rx(msg))

  def test_steering_wheel_disengage(self):
    # Tesla disengages when the user forcibly overrides the locked-in angle steering control
    # Either when the hands on level is high, or if there is a high angle rate fault
    for hands_on_level in range(4):
      for eac_status in range(8):
        for eac_error_code in range(16):
          self.safety.set_controls_allowed(True)

          should_disengage = hands_on_level >= 3 or (eac_status == 0 and eac_error_code == 9)
          self.assertTrue(self._rx(self._angle_meas_msg(0, hands_on_level=hands_on_level, eac_status=eac_status,
                                                        eac_error_code=eac_error_code)))
          self.assertNotEqual(should_disengage, self.safety.get_controls_allowed())
          self.assertEqual(should_disengage, self.safety.get_steering_disengage_prev())

          # Should not recover
          self.assertTrue(self._rx(self._angle_meas_msg(0, hands_on_level=0, eac_status=1, eac_error_code=0)))
          self.assertNotEqual(should_disengage, self.safety.get_controls_allowed())
          self.assertFalse(self.safety.get_steering_disengage_prev())

  def test_autopark_summon_while_enabled(self):
    # We should not respect Autopark that activates while controls are allowed
    self._rx(self._pcm_status_msg(True, 0))

    self._rx(self._pcm_status_msg(True, self.autopark_states["SELFPARK_STARTED"]))
    self.assertTrue(self.safety.get_controls_allowed())
    self.assertTrue(self._tx(self._angle_cmd_msg(0, True)))
    self.assertTrue(self._tx(self._long_control_msg(0, acc_state=self.acc_states["ACC_CANCEL_GENERIC_SILENT"])))

    # We should still not respect Autopark if we disengage cruise
    self._rx(self._pcm_status_msg(False, self.autopark_states["SELFPARK_STARTED"]))
    self.assertFalse(self.safety.get_controls_allowed())
    self.assertTrue(self._tx(self._angle_cmd_msg(0, False)))
    self.assertTrue(self._tx(self._long_control_msg(0, acc_state=self.acc_states["ACC_CANCEL_GENERIC_SILENT"])))

  def test_autopark_summon_behavior(self):
    for autopark_state in range(16):
      self.setUp()  # Each state starts a new manoeuvre, not the previous latch.
      self._rx(self._pcm_status_msg(False, 0))

      # We shouldn't allow controls if Autopark is an active state
      autopark_active = autopark_state in self.active_autopark_states
      self._rx(self._pcm_status_msg(False, autopark_state))
      self._rx(self._pcm_status_msg(True, autopark_state))
      self.assertNotEqual(autopark_active, self.safety.get_controls_allowed())

      # We should also start blocking all inactive/active openpilot msgs
      self.assertNotEqual(autopark_active, self._tx(self._angle_cmd_msg(0, False)))
      self.assertNotEqual(autopark_active, self._tx(self._angle_cmd_msg(0, True)))
      self.assertNotEqual(autopark_active, self._tx(self._long_control_msg(0, acc_state=self.acc_states["ACC_CANCEL_GENERIC_SILENT"])))
      self.assertNotEqual(autopark_active or not self.LONGITUDINAL, self._tx(self._long_control_msg(0, acc_state=self.acc_states["ACC_ON"])))

      # A completed manoeuvre cannot synthesize a new cruise enable. Require
      # cruise off and 200 ms of fresh OEM NONE before the next driver edge.
      if autopark_active:
        self._rx(self._pcm_status_msg(True, 0))
        self.assertFalse(self.safety.get_controls_allowed())
      for i in range(12):
        self.safety.set_timer(1_000_000 + i * 20_000)
        self._rx(self._pcm_status_msg(False, 0))
        self._rx(self._angle_cmd_msg(0, False, increment_timer=False, bus=2))
      self._rx(self._pcm_status_msg(True, 0))
      self.assertTrue(self.safety.get_controls_allowed())
      self.assertTrue(self._tx(self._angle_cmd_msg(0, False)))
      self.assertTrue(self._tx(self._angle_cmd_msg(0, True)))
      self.assertTrue(self._tx(self._long_control_msg(0, acc_state=self.acc_states["ACC_CANCEL_GENERIC_SILENT"])))
      self.assertEqual(self.LONGITUDINAL, self._tx(self._long_control_msg(0, acc_state=self.acc_states["ACC_ON"])))

  def test_steering_control_type(self):
    # Only angle control is allowed (no LANE_KEEP_ASSIST, EMERGENCY_LANE_KEEP, or FSD)
    self.safety.set_controls_allowed(True)
    for steer_control_type in range(8):
      should_tx = steer_control_type in (self.steer_control_types["NONE"],
                                         self.steer_control_types["ANGLE_CONTROL"],
                                         self.steer_control_types["LANE_KEEP_ASSIST"])
      self.assertEqual(should_tx, self._tx(self._angle_cmd_msg(0, state=steer_control_type)))

  def test_stock_lkas_passthrough(self):
    # TODO: make these generic passthrough tests
    no_lkas_msg = self._angle_cmd_msg(0, state=False)
    no_lkas_msg_cam = self._angle_cmd_msg(0, state=True, bus=2)
    lkas_msg_cam = self._angle_cmd_msg(0, state=self.steer_control_types['LANE_KEEP_ASSIST'], bus=2)

    # OP owns steering -> ordinary stock steering is blocked.
    self._rx(self._pcm_status_msg(True))
    self.assertEqual(1, self._rx(no_lkas_msg_cam))
    self.assertEqual(-1, self.safety.safety_fwd_hook(2, no_lkas_msg_cam.addr))
    self.assertTrue(self._tx(no_lkas_msg))

    # stock system sends LKAS -> forwarding, and OP is not allowed to TX
    self.safety.set_controls_allowed(False)
    self.assertEqual(1, self._rx(lkas_msg_cam))
    self.assertEqual(0, self.safety.safety_fwd_hook(2, lkas_msg_cam.addr))
    self.assertFalse(self._tx(no_lkas_msg))

  def test_angle_cmd_when_enabled(self):
    # We properly test lateral acceleration and jerk below
    pass

  def test_lateral_accel_limit(self):
    for speed in np.linspace(0, 40, 100):
      speed = max(speed, 1)
      # match DI_vehicleSpeed rounding on CAN
      speed = round_speed(away_round(speed / 0.08 * 3.6) * 0.08 / 3.6)
      for sign in (-1, 1):
        self.safety.set_controls_allowed(True)
        self._reset_speed_measurement(speed + 1)  # safety fudges the speed

        # angle signal can't represent 0, so it biases one unit down
        angle_unit_offset = -1 if sign == -1 else 0

        # at limit (safety tolerance adds 1)
        max_angle = round_angle(get_max_angle_vm(speed, self.VM, CarControllerParams), angle_unit_offset + 1) * sign
        max_angle = np.clip(max_angle, -self.STEER_ANGLE_MAX, self.STEER_ANGLE_MAX)
        self.safety.set_desired_angle_last(round(max_angle * self.DEG_TO_CAN))

        self.assertTrue(self._tx(self._angle_cmd_msg(max_angle, True)))

        # 1 unit above limit
        max_angle_raw = round_angle(get_max_angle_vm(speed, self.VM, CarControllerParams), angle_unit_offset + 2) * sign
        max_angle = np.clip(max_angle_raw, -self.STEER_ANGLE_MAX, self.STEER_ANGLE_MAX)
        self._tx(self._angle_cmd_msg(max_angle, True))

        # at low speeds max angle is above 360, so adding 1 has no effect
        should_tx = abs(max_angle_raw) >= self.STEER_ANGLE_MAX
        self.assertEqual(should_tx, self._tx(self._angle_cmd_msg(max_angle, True)))

  def test_lateral_jerk_limit(self):
    for speed in np.linspace(0, 40, 100):
      speed = max(speed, 1)
      # match DI_vehicleSpeed rounding on CAN
      speed = round_speed(away_round(speed / 0.08 * 3.6) * 0.08 / 3.6)
      for sign in (-1, 1):  # (-1, 1):
        self.safety.set_controls_allowed(True)
        self._reset_speed_measurement(speed + 1)  # safety fudges the speed
        self._tx(self._angle_cmd_msg(0, True))

        # angle signal can't represent 0, so it biases one unit down
        angle_unit_offset = 1 if sign == -1 else 0

        # Stay within limits
        # Up
        max_angle_delta = round_angle(get_max_angle_delta_vm(speed, self.VM, CarControllerParams), angle_unit_offset) * sign
        self.assertTrue(self._tx(self._angle_cmd_msg(max_angle_delta, True)))

        # Don't change
        self.assertTrue(self._tx(self._angle_cmd_msg(max_angle_delta, True)))

        # Down
        self.assertTrue(self._tx(self._angle_cmd_msg(0, True)))

        # Inject too high rates
        # Up
        max_angle_delta = round_angle(get_max_angle_delta_vm(speed, self.VM, CarControllerParams), angle_unit_offset + 1) * sign
        self.assertFalse(self._tx(self._angle_cmd_msg(max_angle_delta, True)))

        # Don't change
        self.safety.set_desired_angle_last(round(max_angle_delta * self.DEG_TO_CAN))
        self.assertTrue(self._tx(self._angle_cmd_msg(max_angle_delta, True)))

        # Down
        self.assertFalse(self._tx(self._angle_cmd_msg(0, True)))

        # Recover
        self.assertTrue(self._tx(self._angle_cmd_msg(0, True)))
class TestTeslaStockSafety(TestTeslaSafetyBase):

  LONGITUDINAL = False

  def test_cancel(self):
    for acc_state in range(16):
      self.safety.set_controls_allowed(True)
      should_tx = acc_state == self.acc_states["ACC_CANCEL_GENERIC_SILENT"]
      self.assertFalse(self._tx(self._long_control_msg(0, acc_state=acc_state, accel_limits=(self.MIN_ACCEL, self.MAX_ACCEL))))
      self.assertEqual(should_tx, self._tx(self._long_control_msg(0, acc_state=acc_state)))

  def test_no_aeb(self):
    for aeb_event in range(4):
      should_tx = aeb_event == 0
      ret = self._tx(self._long_control_msg(10, acc_state=self.acc_states["ACC_CANCEL_GENERIC_SILENT"], aeb_event=aeb_event))
      self.assertEqual(ret, should_tx)

  def test_stock_aeb_no_cancel(self):
    # No passthrough logic since we always forward DAS_control,
    # but ensure we can't send cancel cmd while stock AEB is active
    no_aeb_msg = self._long_control_msg(10, acc_state=self.acc_states["ACC_CANCEL_GENERIC_SILENT"], aeb_event=0)
    no_aeb_msg_cam = self._long_control_msg(10, aeb_event=0, bus=2)
    aeb_msg_cam = self._long_control_msg(10, aeb_event=1, bus=2)

    # stock system sends no AEB -> no forwarding, and OP is allowed to TX
    self.assertEqual(1, self._rx(no_aeb_msg_cam))
    self.assertEqual(0, self.safety.safety_fwd_hook(2, no_aeb_msg_cam.addr))
    self.assertTrue(self._tx(no_aeb_msg))

    # stock system sends AEB -> forwarding, and OP is not allowed to TX
    self.assertEqual(1, self._rx(aeb_msg_cam))
    self.assertEqual(0, self.safety.safety_fwd_hook(2, aeb_msg_cam.addr))
    self.assertFalse(self._tx(no_aeb_msg))


class TestTeslaFSD14StockSafety(TestTeslaStockSafety):
  SAFETY_PARAM = TeslaSafetyFlags.FSD_14


class TestTeslaLongitudinalSafety(TestTeslaSafetyBase):
  SAFETY_PARAM = TeslaSafetyFlags.LONG_CONTROL

  RELAY_MALFUNCTION_ADDRS = {0: (MSG_DAS_steeringControl, MSG_APS_eacMonitor, MSG_DAS_Control)}
  FWD_BLACKLISTED_ADDRS = {2: [MSG_DAS_steeringControl, MSG_APS_eacMonitor, MSG_DAS_Control]}

  def test_no_aeb(self):
    for aeb_event in range(4):
      self.assertEqual(self._tx(self._long_control_msg(10, aeb_event=aeb_event)), aeb_event == 0)

  def test_stock_aeb_passthrough(self):
    no_aeb_msg = self._long_control_msg(10, aeb_event=0)
    no_aeb_msg_cam = self._long_control_msg(10, aeb_event=0, bus=2)
    aeb_msg_cam = self._long_control_msg(10, aeb_event=1, bus=2)

    # stock system sends no AEB -> no forwarding, and OP is allowed to TX
    self.safety.set_controls_allowed(True)
    self.assertEqual(1, self._rx(no_aeb_msg_cam))
    self.assertEqual(-1, self.safety.safety_fwd_hook(2, no_aeb_msg_cam.addr))
    self.assertTrue(self._tx(no_aeb_msg))

    # stock system sends AEB -> forwarding, and OP is not allowed to TX
    self.assertEqual(1, self._rx(aeb_msg_cam))
    self.assertEqual(0, self.safety.safety_fwd_hook(2, aeb_msg_cam.addr))
    self.assertFalse(self._tx(no_aeb_msg))

  def test_prevent_reverse(self):
    # Note: Tesla can reverse while at a standstill if both accel_min and accel_max are negative.
    self.safety.set_controls_allowed(True)

    # accel_min and accel_max are positive
    self.assertTrue(self._tx(self._long_control_msg(set_speed=10, accel_limits=(1.1, 0.8))))
    self.assertTrue(self._tx(self._long_control_msg(set_speed=0, accel_limits=(1.1, 0.8))))

    # accel_min and accel_max are both zero
    self.assertTrue(self._tx(self._long_control_msg(set_speed=10, accel_limits=(0, 0))))
    self.assertTrue(self._tx(self._long_control_msg(set_speed=0, accel_limits=(0, 0))))

    # accel_min and accel_max have opposing signs
    self.assertTrue(self._tx(self._long_control_msg(set_speed=10, accel_limits=(-0.8, 1.3))))
    self.assertTrue(self._tx(self._long_control_msg(set_speed=0, accel_limits=(0.8, -1.3))))
    self.assertTrue(self._tx(self._long_control_msg(set_speed=0, accel_limits=(0, -1.3))))

    # accel_min and accel_max are negative
    self.assertFalse(self._tx(self._long_control_msg(set_speed=10, accel_limits=(-1.1, -0.6))))
    self.assertFalse(self._tx(self._long_control_msg(set_speed=0, accel_limits=(-0.6, -1.1))))
    self.assertFalse(self._tx(self._long_control_msg(set_speed=0, accel_limits=(-0.1, -0.1))))


class TestTeslaFSD14LongitudinalSafety(TestTeslaLongitudinalSafety):
  SAFETY_PARAM = TeslaSafetyFlags.LONG_CONTROL | TeslaSafetyFlags.FSD_14


class TestTeslaIgnition(common.SafetyTestBase):
  DBC = "tesla_model3_party"
  SAFETY_MODEL = None

  TX_MSGS: list = []

  def _msg(self, counter, state):
    return self.packer.make_can_msg_safety("VCFRONT_LVPowerState", 0,
                                           {"VCFRONT_LVPowerStateCounter": counter,
                                            "VCFRONT_vehiclePowerState": state})

  # VEHICLE_POWER_STATE_DRIVE=3 (counter-gated)
  def test_ignition_on(self):
    for i in range(16):
      self.safety.init_tests()
      self.safety.ignition_can_hook(self._msg(i, 3))
      self.assertFalse(self.safety.get_ignition_can())
      self.safety.ignition_can_hook(self._msg((i + 1) % 16, 3))
      self.assertTrue(self.safety.get_ignition_can())

  def test_ignition_off(self):
    self.safety.ignition_can_hook(self._msg(0, 3))
    self.safety.ignition_can_hook(self._msg(1, 3))
    self.assertTrue(self.safety.get_ignition_can())
    self.safety.ignition_can_hook(self._msg(2, 2))
    self.safety.ignition_can_hook(self._msg(3, 2))
    self.assertFalse(self.safety.get_ignition_can())
class TestTeslaVehicleBusSafety(TestTeslaSafetyBase):

  LONGITUDINAL = False

  def test_rx_minimum_frequency(self):
    values = {0x155: {"ESP_wheelSpeedsQF": 1}, 0x145: {"ESP_driverBrakeApply": 1}, 0x257: {"DI_vehicleSpeed": 0}}
    for ignore_frequency_check in (False, True):
      with self.subTest(ignore_frequency_check=ignore_frequency_check):
        self.setUp()
        cfg = self.safety.current_safety_config
        ui_status = cfg.rx_checks[cfg.rx_checks_len - 1].msg[0]
        self.assertEqual((ui_status.addr, ui_status.bus, ui_status.frequency), (0x3DF, 1, 2))
        ui_status.ignore_frequency_check = ignore_frequency_check
        for ts in range(0, 2_000_001, 10_000):
          self.safety.set_timer(ts)
          for i in range(cfg.rx_checks_len):
            msg = cfg.rx_checks[i].msg[0]
            if ts % (1_000_000 // msg.frequency) == 0:
              packer = self.packer_adas if msg.bus == CANBUS.vehicle else self.packer
              self.assertTrue(self._rx(packer.make_can_msg_safety(msg.addr, msg.bus, values.get(msg.addr, {}))))
          if ts and ts % 1_000_000 == 0:
            self.safety.set_controls_allowed(True)
            self.safety.safety_tick()
            self.assertTrue(self.safety.safety_config_valid())
            self.assertEqual(self.safety.safety_rx_checks_invalid, not ignore_frequency_check)
            self.assertEqual(self.safety.get_controls_allowed(), ignore_frequency_check)

  def setUp(self):
    super().setUp()
    self.safety = libsafety_py.libsafety
    self.packer_adas = CANPackerSafety("tesla_model3_vehicle")
    self.safety.set_current_safety_param_sp(TeslaSafetyFlagsSP.HAS_VEHICLE_BUS | TeslaSafetyFlagsSP.MADS_SCREEN_BUTTON_3_FINGER)
    self.safety.set_safety_hooks(CarParams.SafetyModel.tesla, 0)
    self.safety.init_tests()

  def _lkas_button_msg(self, enabled):
    values = {"UI_activeTouchPoints": 3 if enabled else 0}
    return self.packer_adas.make_can_msg_safety("UI_status2", CANBUS.vehicle, values)

  def _set_mads_screen_button_config(self, finger_flag):
    param_sp = TeslaSafetyFlagsSP.HAS_VEHICLE_BUS
    if finger_flag is not None:
      param_sp |= finger_flag
    self.safety.set_current_safety_param_sp(param_sp)
    self.safety.set_safety_hooks(CarParams.SafetyModel.tesla, 0)
    self.safety.init_tests()

  def _touch_points_msg(self, touch_points):
    return self.packer_adas.make_can_msg_safety("UI_status2", CANBUS.vehicle, {"UI_activeTouchPoints": touch_points})

  def test_mads_screen_button_finger_count_match(self):
    """Configured finger count must match received touch-point count to register a MADS button press."""
    configs = [
      (TeslaSafetyFlagsSP.MADS_SCREEN_BUTTON_3_FINGER, 3),
      (TeslaSafetyFlagsSP.MADS_SCREEN_BUTTON_4_FINGER, 4),
      (TeslaSafetyFlagsSP.MADS_SCREEN_BUTTON_5_FINGER, 5),
    ]
    for config_flag, config_count in configs:
      for actual in (0, 3, 4, 5):
        with self.subTest(configured=config_count, actual=actual):
          self._set_mads_screen_button_config(config_flag)
          self._rx(self._touch_points_msg(actual))
          expected = 1 if actual == config_count else 0  # PRESSED vs NOT_PRESSED
          self.assertEqual(expected, self.safety.get_mads_button_press())

  def test_mads_screen_button_disabled(self):
    """With no finger-count flag set, touch messages must not change the MADS button state from UNAVAILABLE."""
    self._set_mads_screen_button_config(None)
    for actual in (0, 3, 4, 5):
      with self.subTest(actual=actual):
        self._rx(self._touch_points_msg(actual))
        self.assertEqual(-1, self.safety.get_mads_button_press())  # UNAVAILABLE
class TestTeslaStockApSafety(unittest.TestCase):
  def setUp(self):
    self.safety = libsafety_py.libsafety
    self.packer = CANPackerSafety("tesla_model3_party")

  def _init(self, param, param_sp):
    self.safety.set_current_safety_param_sp(TeslaSafetyFlagsSP.HAS_VEHICLE_BUS | param_sp)
    self.safety.set_safety_hooks(CarParams.SafetyModel.tesla, param)
    self.safety.init_tests()
    self.safety.set_controls_allowed(True)

  def test_stock_ap(self):
    ops = (self.packer.make_can_msg_safety("DAS_steeringControl", 0, {"DAS_steeringAngleRequest": 0, "DAS_steeringControlType": 1}),
           self.packer.make_can_msg_safety("DAS_control", 0, {"DAS_setSpeed": 10, "DAS_accState": 4}),
           self.packer.make_can_msg_safety("APS_eacMonitor", 0, {}))
    for param in (0, TeslaSafetyFlags.LONG_CONTROL):
      with self.subTest(param=param):
        self._init(param, TeslaSafetyFlagsSP.STOCK_AP)
        for addr in (MSG_DAS_steeringControl, MSG_DAS_Control, MSG_APS_eacMonitor):
          self.assertEqual(0, self.safety.safety_fwd_hook(2, addr))  # SA1
        for msg in ops:
          self.assertFalse(self.safety.safety_tx_hook(msg))  # SA2
        self._init(param, 0)
        self.assertEqual(-1, self.safety.safety_fwd_hook(2, MSG_DAS_steeringControl))  # SA3



class TestTeslaCoexist(unittest.TestCase):
  def setUp(self):
    self.s = libsafety_py.libsafety
    self.p = CANPackerSafety("tesla_model3_party")
    self.reset()

  def reset(self, flags=TeslaSafetyFlagsSP.EAP_COEXIST, param=1):
    self.s.set_current_safety_param_sp(flags)
    self.s.set_safety_hooks(CarParams.SafetyModel.tesla, param)
    self.s.init_tests()
    self.p = CANPackerSafety("tesla_model3_party")
    self.rx("DI_state", 0, DI_cruiseState=0)

  def rx(self, name, bus=2, **values):
    pkt = self.p.make_can_msg_safety(name, bus, values)
    valid = libsafety_py.ffi.new("bool *")
    fwd = self.s.safety_rx_fwd_hook(pkt, valid, True)
    self.assertTrue(valid[0], name)
    return fwd

  def tx(self, name="DAS_control", **values):
    if name == "DAS_control":
      values = {"DAS_accState": 4, "DAS_accelMin": 0, "DAS_accelMax": 0, **values}
    return self.s.safety_tx_hook(self.p.make_can_msg_safety(name, 0, values))

  def routes(self, lat, long):
    for addr, blocked in ((0x488, lat), (0x27D, lat), (0x2B9, long)):
      self.assertEqual(self.s.safety_fwd_hook(2, addr), -1 if blocked else 0, hex(addr))

  def engage(self):
    self.rx("DI_state", 0, DI_cruiseState=2)
    self.assertTrue(self.s.get_controls_allowed())
    self.routes(False, False)
    self.assertFalse(self.tx("APS_eacMonitor"))
    self.assertTrue(self.tx("DAS_steeringControl", DAS_steeringControlType=1, DAS_steeringAngleRequest=0))
    self.assertTrue(self.tx("APS_eacMonitor"))
    self.routes(True, False)
    self.assertTrue(self.tx())
    self.routes(True, True)

  def test_status_and_first_steer_yield(self):
    for name, field, states in (("DAS_status", "DAS_autopilotState", (3, 4, 5, 6, 8)),
                                ("DAS_steeringControl", "DAS_steeringControlType", range(1, 8))):
      for state in states:
        self.reset()
        self.engage()
        self.s.set_controls_allowed_lateral(True)
        self.assertEqual(self.rx(name, **{field: state}), 0)
        self.routes(False, False)
        self.assertFalse(self.s.get_controls_allowed())
        self.assertFalse(self.s.get_controls_allowed_lateral())
        self.assertFalse(self.tx())
        self.assertFalse(self.tx(DAS_accState=13))
        self.assertFalse(self.tx("APS_eacMonitor"))
        self.assertEqual(self.rx("DAS_control", DAS_accState=4), 0)
        self.rx(name, **{field: 0})
        self.rx("DI_state", 0, DI_cruiseState=2)
        self.assertFalse(self.s.get_controls_allowed(), "residual TACC must not re-enable OP")
        self.assertTrue(self.tx(DAS_accState=13))
        self.rx("DI_state", 0, DI_cruiseState=0)
        self.engage()

  def test_bad_status_never_grants_or_revokes(self):
    self.engage()
    self.rx("DAS_status", DAS_autopilotState=2, DAS_statusCounter=0)
    for bad_checksum in (True, False):
      msg = self.p.make_can_msg_safety("DAS_status", 2, {"DAS_autopilotState": 5, "DAS_statusCounter": 6})
      if bad_checksum:
        msg[0].data[7] ^= 1
      self.assertFalse(self.s.safety_rx_hook(msg))
      self.routes(True, True)
    self.rx("DAS_status", DAS_autopilotState=3, DAS_statusCounter=7)
    msg = self.p.make_can_msg_safety("DAS_status", 2, {"DAS_autopilotState": 2, "DAS_statusCounter": 10})
    self.assertFalse(self.s.safety_rx_hook(msg))
    self.routes(False, False)

  def test_timeouts_standby_vetoes_and_limits(self):
    for start in (1000, 0xffff0000):
      for active in (False, True):
        self.reset()
        self.s.set_timer(start)
        self.assertFalse(self.tx())
        self.rx("DAS_control", DAS_accState=0)
        for bad in (dict(DAS_accelMin=-.04), dict(DAS_accelMax=.04), dict(DAS_accState=3), dict(DAS_aebEvent=1)):
          self.assertFalse(self.tx(**bad))
        self.routes(False, False)
        if active:
          self.engage()
          self.assertFalse(self.tx(DAS_accelMax=2.04))
        self.assertTrue(self.tx())
        self.s.set_timer((start + 150000) & 0xffffffff)
        self.routes(active, True)
        self.assertEqual(self.rx("DAS_control", DAS_accState=0), -1)
        self.s.set_timer((start + 150001) & 0xffffffff)
        self.routes(False, False)
        self.assertEqual(self.rx("DAS_control", DAS_accState=0), 0)
    for veto in ("aeb", "stock", "parking", "acc", "brake"):
      self.reset()
      self.rx("DAS_control", DAS_accState=0)
      self.assertTrue(self.tx())
      if veto == "stock":
        self.s.test_long_fixture_stock()
      elif veto == "parking":
        self.rx("DI_state", 0, DI_autoparkState=5)
      elif veto == "brake":
        self.rx("ESP_status", 0, ESP_driverBrakeApply=2)
      else:
        self.assertEqual(self.rx("DAS_control", DAS_accState=4 if veto == "acc" else 0, DAS_aebEvent=int(veto == "aeb")), 0)
      self.routes(False, False)
      self.assertFalse(self.tx(), veto)

  def test_gas_neutral_standby_and_long_only_ownership(self):
    self.rx("DAS_control", DAS_accState=0)
    self.rx("DI_systemStatus", 0, DI_accelPedalPos=10)
    for cruise in (0, 2):
      self.rx("DI_state", 0, DI_cruiseState=cruise)
      self.assertEqual(self.s.get_controls_allowed(), cruise == 2)
      self.assertTrue(self.tx())
      self.assertFalse(self.tx(DAS_accelMax=.04))
      self.assertFalse(self.tx("APS_eacMonitor"))
      self.assertFalse(self.tx("DAS_steeringControl", DAS_steeringControlType=0))
      self.routes(False, True)
      self.assertEqual(self.rx("DAS_control", DAS_accState=0), -1)
    self.rx("DI_systemStatus", 0, DI_accelPedalPos=0)
    self.assertTrue(self.tx(DAS_accelMax=.04))
    self.routes(False, True)
    # Neutral 0x2B9 while OP already owns long must refresh long_owned so OEM acc 0->4 never leaks a frame.
    self.s.set_timer(100_000)
    self.rx("DAS_control", DAS_accState=0)
    self.assertTrue(self.tx())
    self.s.set_timer(200_000)
    self.assertEqual(self.rx("DAS_control", DAS_accState=4), -1)
    self.routes(False, True)
    self.assertTrue(self.tx(DAS_accState=13))
    self.routes(False, False)

  def epas_copy(self, addr, data, bus=0, destination=2, extended=False):
    raw = libsafety_py.make_CANPacket(addr, bus, data)
    raw.extended = extended
    original = bytes(libsafety_py.ffi.buffer(raw))
    valid = libsafety_py.ffi.new("bool *")
    self.assertEqual(self.s.safety_rx_fwd_hook(raw, valid, True), 2 if bus == 0 else 0)
    forwarded = libsafety_py.ffi.new("CANPacket_t *", raw[0])
    self.s.safety_fwd_modify_hook(forwarded, destination)
    self.assertEqual(bytes(libsafety_py.ffi.buffer(raw)), original)
    return bytes(forwarded.data[0:len(data)])

  def epas_370(self, **values):
    pkt = self.p.make_can_msg_safety("EPAS3S_sysStatus", 0, {"EPAS3S_eacStatus": 2, **values})
    return bytes(pkt.data[0:8])

  def test_epas_forward_copy_only_and_faults(self):
    self.engage()
    active = self.epas_370(EPAS3S_sysStatusCounter=9)
    expected = active[:6] + bytes([active[6] - 0x20, (active[7] - 0x20) % 256])
    self.assertEqual(self.epas_copy(0x370, active), expected)
    active_031 = bytes.fromhex("51768224de1aa221")
    self.assertEqual(self.epas_copy(0x031, active_031), bytes.fromhex("69568224de1aa210"))

    for values in ({"EPAS3S_eacStatus": 0}, {"EPAS3S_eacStatus": 1}, {"EPAS3S_eacStatus": 3},
                   {"EPAS3S_eacErrorCode": 4}, {"EPAS3S_steeringFault": 1}):
      data = self.epas_370(**values)
      self.assertEqual(self.epas_copy(0x370, data), data)
    bad_370 = active[:-1] + bytes([active[-1] ^ 1])
    self.assertEqual(self.epas_copy(0x370, bad_370), bad_370)
    for raw in ("50568224de1aa210", "50768224de1aa221", "a4568224de1aa200", "4c568224de1aa208",
                "69568224de1aa210", "76768224de1aa222", "06768224de1aa210", "e8668224de1aa221"):
      data = bytes.fromhex(raw)
      self.assertEqual(self.epas_copy(0x031, data), data)
    self.assertEqual(self.epas_copy(0x031, active_031, bus=2), active_031)
    self.assertEqual(self.epas_copy(0x031, active_031, destination=0), active_031)
    self.assertEqual(self.epas_copy(0x031, active_031, extended=True), active_031)
    self.assertEqual(self.epas_copy(0x031, active_031[:7]), active_031[:7])

  def test_epas_release_tail_expires_and_never_masks_stock(self):
    active = bytes.fromhex("51768224de1aa221")
    masked = bytes.fromhex("69568224de1aa210")
    for start in (1000, 0xffff0000):
      self.reset()
      self.s.set_timer(start)
      self.engage()
      self.s.set_timer((start + 20_000) & 0xffffffff)
      self.assertTrue(self.tx("DAS_steeringControl", DAS_steeringControlType=0, DAS_steeringAngleRequest=0))
      self.rx("DI_state", 0, DI_cruiseState=0)
      self.routes(False, False)
      self.assertEqual(self.epas_copy(0x031, active), masked)
      self.s.set_timer((start + 150_000) & 0xffffffff)
      self.assertEqual(self.epas_copy(0x031, active), masked)
      self.s.set_timer((start + 150_001) & 0xffffffff)
      self.assertEqual(self.epas_copy(0x031, active), active)
      self.s.set_timer(start)
      self.assertEqual(self.epas_copy(0x031, active), active)
    for stock, value in (("DAS_status", {"DAS_autopilotState": 4}),
                         ("DAS_steeringControl", {"DAS_steeringControlType": 2}),
                         ("DI_state", {"DI_autoparkState": 5}),
                         ("DI_state", {"DI_autoparkState": 9})):
      self.reset()
      self.engage()
      self.rx(stock, 0 if stock == "DI_state" else 2, **value)
      self.assertEqual(self.epas_copy(0x031, active), active)
    for flags in (0, TeslaSafetyFlagsSP.STOCK_AP | TeslaSafetyFlagsSP.EAP_COEXIST):
      self.reset(flags)
      self.rx("DI_state", 0, DI_cruiseState=2)
      self.tx("DAS_steeringControl", DAS_steeringControlType=1, DAS_steeringAngleRequest=0)
      self.assertEqual(self.epas_copy(0x031, active), active)

  def test_expired_leases_cannot_return_after_a_full_wrap(self):
    active = bytes.fromhex("51768224de1aa221")
    start = 0xffff0000
    for tick in (False, True):
      for standby in (False, True):
        self.reset()
        self.s.set_timer(start)
        if standby:
          self.rx("DAS_control", DAS_accState=0)
          self.assertTrue(self.tx())
          self.routes(False, True)
        else:
          self.engage()
        self.s.set_timer((start + 150_001) & 0xffffffff)
        if tick:
          self.s.safety_tick()
        else:
          self.rx("DI_systemStatus", 0, DI_accelPedalPos=5)
        self.s.set_timer(start)
        self.s.set_controls_allowed(not standby)
        self.routes(False, False)
        self.assertEqual(self.epas_copy(0x031, active), active)

  def test_stock_precedence_and_aeb(self):
    self.engage()
    self.assertEqual(self.rx("DAS_control", DAS_aebEvent=1), 0)
    self.routes(True, False)
    self.assertFalse(self.tx(DAS_accState=13))
    for param in (0, 1, 3):
      self.reset(TeslaSafetyFlagsSP.STOCK_AP | TeslaSafetyFlagsSP.EAP_COEXIST, param)
      self.s.set_controls_allowed(True)
      self.routes(False, False)
      self.assertFalse(self.tx())
      self.assertFalse(self.tx(DAS_accState=13))
      self.assertFalse(self.tx("APS_eacMonitor"))
      self.assertFalse(self.tx("DAS_steeringControl", DAS_steeringControlType=1, DAS_steeringAngleRequest=0))

  def test_g8_drain_in_both_directions(self):
    from opendbc.safety.tests.test_tesla_long_owner_contract import OwnerDrive, long_msg, STOCK, SP, assert_handoffs
    self.s.set_current_safety_param_sp(TeslaSafetyFlagsSP.EAP_COEXIST)
    d = OwnerDrive()
    self.routes(False, False)
    d.takeover()
    self.routes(False, True)
    d.peer("EPAS3S_sysStatus", {"EPAS3S_internalSAS": 0})
    self.assertTrue(self.tx("DAS_steeringControl", DAS_steeringControlType=1, DAS_steeringAngleRequest=0))
    self.routes(True, True)
    self.assertEqual(d.reply(STOCK)[2], STOCK)
    d.set_time(40_000)
    self.assertEqual(d.rx(long_msg(1))[0], -1)
    d.set_time(80_000)
    d.peers()
    self.assertEqual(d.rx(long_msg(2))[0], 0)
    self.assertEqual(d.owner, STOCK)
    self.routes(True, False)
    self.assertFalse(d.tx(3))
    self.assertEqual(d.reply(SP)[2], SP)
    d.set_time(90_000)
    self.assertTrue(d.tx(3))
    assert_handoffs(self, d.outputs)


if __name__ == "__main__":
  unittest.main()
