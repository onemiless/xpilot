#pragma once

#include "opendbc/safety/declarations.h"

#define TESLA_COMMON_RX_CHECKS \
  {.msg = {{0x2b9, 2, 8, 25U, .max_counter = 7U, .ignore_quality_flag = true}, { 0 }, { 0 }}},    /* DAS_control */                                  \
  {.msg = {{0x488, 2, 4, 50U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},   /* DAS_steeringControl */                          \
  {.msg = {{0x257, 0, 8, 50U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},   /* DI_speed (speed in kph) */                      \
  {.msg = {{0x155, 0, 8, 50U, .max_counter = 15U}, { 0 }, { 0 }}},                                /* ESP_B (2nd speed in kph) */                     \
  {.msg = {{0x370, 0, 8, 100U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  /* EPAS3S_sysStatus (steering angle) */            \
  {.msg = {{0x118, 0, 8, 100U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  /* DI_systemStatus (gas pedal) */                  \
  {.msg = {{0x145, 0, 8, 50U, .max_counter = 15U}, { 0 }, { 0 }}},                                /* ESP_status (brakes) */                          \
  {.msg = {{0x286, 0, 8, 10U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},   /* DI_state (acc state) */                         \
  {.msg = {{0x311, 0, 7, 10U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},   /* UI_warning (blinkers, buckle switch & doors) */ \

#define TESLA_VEHICLE_BUS_ADDR_CHECK \
  {.msg = {{0x3DF, 1, 8, 2U, .ignore_checksum = true, .ignore_counter = true, .ignore_quality_flag = true, .ignore_frequency_check = true}, { 0 }, { 0 }}},    /* UI_status2 */ \

static bool tesla_longitudinal = false;
static bool tesla_fsd_14 = false;
static bool tesla_stock_aeb = false;

// Only rising edges while controls are not allowed are considered for these systems:
// TODO: Only LKAS (non-emergency) is currently supported since we've only seen it
static bool tesla_stock_lkas = false;
static bool tesla_stock_lkas_prev = false;

// Only Summon is currently supported due to Autopark not setting Autopark state properly
static bool tesla_autopark = false;
// xpilot stock AP mode (EAP plugin): forward every stock AP frame, openpilot sends no steering/long/EAC frames
static bool tesla_stock_ap = false;
static bool tesla_autopark_prev = false;
static bool tesla_eap_coexist = false;
static bool tesla_stock_ap_active = false;
static bool tesla_stock_acc_off = false;
static bool tesla_op_lat_owned = false;
static bool tesla_op_long_owned = false;
static bool tesla_op_long_standby = false;
static bool tesla_op_steer_active = false;
static uint32_t tesla_op_lat_ts = 0U;
static uint32_t tesla_op_long_ts = 0U;
static uint32_t tesla_standby_ts = 0U;
static uint32_t tesla_op_steer_active_ts = 0U;
#define TESLA_OWNERSHIP_US 150000U

// Standby steering is ambiguous until a fresh ordinary-AP status resolves it.
// This observation is separate from confirmed parking and from G8 long owner.
static bool tesla_maneuver_candidate = false;
static bool tesla_maneuver_confirmed = false;
static uint32_t tesla_maneuver_started = 0U;
static bool tesla_maneuver_cruise = false;
static uint32_t tesla_maneuver_cruise_ts = 0U;
static bool tesla_maneuver_di_seen = false;
static bool tesla_maneuver_pending = false;
static uint32_t tesla_maneuver_pending_ts = 0U;
static bool tesla_maneuver_steer = false;
static uint32_t tesla_maneuver_steer_ts = 0U;
static bool tesla_maneuver_summon = false;
static bool tesla_maneuver_request = false;
static uint32_t tesla_maneuver_status_ts = 0U;
static bool tesla_maneuver_status_seen = false;
static uint8_t tesla_maneuver_status_counter = 0U;
static uint32_t tesla_maneuver_clear_ts = 0U;
static bool tesla_maneuver_clearing = false;
static bool tesla_driver_steering_disengage = false;

static bool tesla_maneuver_blocked(void) {
  return tesla_maneuver_candidate || tesla_maneuver_confirmed;
}

static bool tesla_stock_in_control(void) {
  return tesla_stock_ap || tesla_autopark || tesla_maneuver_blocked() || tesla_stock_ap_active || tesla_stock_lkas;
}

// Clear expired state during RX and periodic ticks so it stays expired across timer wraps.
static void tesla_expire_ownership(uint32_t now) {
  tesla_op_lat_owned = tesla_op_lat_owned && (safety_get_ts_elapsed(now, tesla_op_lat_ts) <= TESLA_OWNERSHIP_US);
  tesla_op_long_owned = tesla_op_long_owned && (safety_get_ts_elapsed(now, tesla_op_long_ts) <= TESLA_OWNERSHIP_US);
  tesla_op_long_standby = tesla_op_long_standby && (safety_get_ts_elapsed(now, tesla_standby_ts) <= TESLA_OWNERSHIP_US);
  tesla_op_steer_active = tesla_op_steer_active && (safety_get_ts_elapsed(now, tesla_op_steer_active_ts) <= TESLA_OWNERSHIP_US);
}

static bool tesla_is_op_lat_owned(void) {
  return tesla_op_lat_owned && (controls_allowed || controls_allowed_lateral) && !tesla_stock_in_control() &&
         (safety_get_ts_elapsed(microsecond_timer_get(), tesla_op_lat_ts) <= TESLA_OWNERSHIP_US);
}

static bool tesla_should_mask_epas_eac(void) {
  return tesla_is_op_lat_owned() ||
         (tesla_op_steer_active && (safety_get_ts_elapsed(microsecond_timer_get(), tesla_op_steer_active_ts) <= TESLA_OWNERSHIP_US));
}

static void tesla_coexist_yield(void) {
  tesla_op_lat_owned = false;
  tesla_op_long_owned = false;
  tesla_op_long_standby = false;
  tesla_op_steer_active = false;
  controls_allowed = false;
  mads_exit_controls(MADS_DISENGAGE_REASON_STEERING_DISENGAGE);
  controls_allowed_lateral = false;
  m_mads_state.controls_requested_lateral = false;
  mads_button_press = MADS_BUTTON_NOT_PRESSED;
  steering_disengage = true;
}

static bool tesla_op_inactive(void) {
  // A safety fault can drop permission while selfdrived is still engaged.
  // Standby passthrough must not turn that transient into a stock-AP takeover.
  return !(controls_allowed || controls_allowed_lateral || heartbeat_engaged ||
           (m_mads_state.system_enabled && heartbeat_engaged_mads));
}

static void tesla_maneuver_reset(void) {
  tesla_maneuver_candidate = false;
  tesla_maneuver_confirmed = false;
  tesla_maneuver_started = 0U;
  tesla_maneuver_cruise = false;
  tesla_maneuver_cruise_ts = 0U;
  tesla_maneuver_di_seen = false;
  tesla_maneuver_pending = false;
  tesla_maneuver_pending_ts = 0U;
  tesla_maneuver_steer = false;
  tesla_maneuver_steer_ts = 0U;
  tesla_maneuver_summon = false;
  tesla_maneuver_request = false;
  tesla_maneuver_status_ts = 0U;
  tesla_maneuver_status_seen = false;
  tesla_maneuver_status_counter = 0U;
  tesla_maneuver_clear_ts = 0U;
  tesla_maneuver_clearing = false;
  tesla_driver_steering_disengage = false;
}

static void tesla_maneuver_permissions(bool update_cruise) {
  bool blocked = tesla_maneuver_blocked();
  if (tesla_eap_coexist) {
    // Consume the raw edge even when yielding. EAP -> TACC is not a new driver request.
    if (update_cruise) {
      pcm_cruise_check(tesla_maneuver_cruise);
    }
    steering_disengage = tesla_driver_steering_disengage || tesla_stock_in_control();
    if (tesla_stock_in_control()) {
      tesla_coexist_yield();
    }
  } else {
    if (update_cruise || blocked) {
      pcm_cruise_check(tesla_maneuver_cruise && !tesla_autopark && !blocked);
    }
    steering_disengage = tesla_driver_steering_disengage || blocked;
    if (blocked) {
      controls_allowed_lateral = false;
      mads_exit_controls(MADS_DISENGAGE_REASON_STEERING_DISENGAGE);
      mads_button_press = MADS_BUTTON_NOT_PRESSED;
    }
  }
}

// Optional 2 Hz status: validate it independently, rather than making its
// absence a mandatory RX fault on older cars or pretending it runs at 10 Hz.
// Called by the RX dispatcher; no plugin rule may authorize this address.
static bool tesla_maneuver_status_rx(const CANPacket_t *msg) {
  bool valid = false;
  if (msg_matches(msg, 0x39bU, 2U) && (GET_LEN(msg) == 8U) && (msg->extended == 0U)) {
    uint8_t sum = 0x9eU;
    for (int i = 0; i < 7; i++) {
      sum += msg->data[i];
    }
    if (sum == msg->data[7]) {
      uint32_t now = microsecond_timer_get();
      uint8_t counter = (msg->data[6] >> 4) & 0xfU;
      valid = !tesla_maneuver_status_seen ||
              (counter == ((tesla_maneuver_status_counter + 1U) % 16U));
      tesla_maneuver_status_counter = counter;
      if (valid) {
        bool was_blocked = tesla_maneuver_blocked();
        tesla_maneuver_status_seen = true;
        tesla_maneuver_status_ts = now;
        tesla_maneuver_request = GET_BIT(msg, 26U);
        int ap_state = msg->data[0] & 0xfU;
        if (tesla_eap_coexist) {
          tesla_stock_ap_active = ((ap_state >= 3) && (ap_state <= 6)) || (ap_state == 8);
        }
        if (tesla_maneuver_request) {
          tesla_maneuver_confirmed = true;
          tesla_maneuver_pending = false;
        } else if (tesla_maneuver_candidate && !tesla_maneuver_confirmed && tesla_maneuver_pending &&
                   tesla_maneuver_cruise && (ap_state >= 3) && (ap_state <= 6) &&
                   (safety_get_ts_elapsed(now, tesla_maneuver_started) > 0U) &&
                   (safety_get_ts_elapsed(now, tesla_maneuver_pending_ts) <= 1000000U) &&
                   (safety_get_ts_elapsed(now, tesla_maneuver_cruise_ts) <= 200000U)) {
          tesla_maneuver_candidate = false;
          tesla_maneuver_pending = false;
        } else {
        }
        tesla_maneuver_permissions(was_blocked);
      }
    }
  }
  return valid;
}

// Detected VEHICLE bus
extern bool tesla_has_vehicle_bus;
bool tesla_has_vehicle_bus = false;

// Configured MADS screen button finger count (0 = disabled, 3-5 = expected touch-point count)
extern uint8_t tesla_mads_screen_button_fingers;
uint8_t tesla_mads_screen_button_fingers = 0U;

#define TESLA_LONG_STOCK 0U
#define TESLA_LONG_SP 1U
#define TESLA_LONG_NONE 255U
#define TESLA_LONG_OK 0U
#define TESLA_LONG_MODE 1U
#define TESLA_LONG_ARGUMENT 2U
#define TESLA_LONG_NOT_CAPABLE 3U
#define TESLA_LONG_DISENGAGED 4U
#define TESLA_LONG_STANDSTILL 5U
#define TESLA_LONG_AEB 6U
#define TESLA_LONG_GAS 7U
#define TESLA_LONG_BRAKE 8U
#define TESLA_LONG_AUTOPARK 9U
#define TESLA_LONG_RX_INVALID 10U
#define TESLA_LONG_OEM_STALE 11U
#define TESLA_LONG_OEM_INACTIVE 12U
#define TESLA_LONG_DEADLINE 13U
#define TESLA_LONG_COUNTER 14U
#define TESLA_LONG_ENVELOPE 15U
#define TESLA_LONG_LIMIT 16U
#define TESLA_LONG_RELAY 17U
#define TESLA_LONG_BUSY 18U
#define TESLA_LONG_SP_STALE 19U
#define TESLA_LONG_DRAIN_TIMEOUT 20U
#define TESLA_LONG_PENDING_US 250000U
#define TESLA_LONG_DRAIN_US 50000U
#define TESLA_LONG_FRESH_US 60000U
#define TESLA_LONG_MIN_GAP_US 5000U
#define TESLA_LONG_MAX_GAP_US 80000U

typedef struct {
  uint32_t ts;
  int min;
  int max;
  uint8_t counter;
  uint8_t acc_state;
  bool valid;
} TeslaLongFrame;

static uint8_t tesla_long_owner = TESLA_LONG_STOCK;
static uint8_t tesla_long_pending = TESLA_LONG_NONE;
// App control/health share this state; body has neither consumer.
// cppcheck-suppress misra-c2012-8.9
static uint8_t tesla_long_refusal = TESLA_LONG_OK;
static uint32_t tesla_long_request_ts = 0U;
static uint32_t tesla_long_drain_ts = 0U;
static bool tesla_long_drain = false;
static TeslaLongFrame tesla_long_oem = {0};
static TeslaLongFrame tesla_long_forwarded = {0};
static TeslaLongFrame tesla_long_sp = {0};

static bool tesla_is_op_long_owned(void) {
  return tesla_op_long_owned && (controls_allowed || controls_allowed_lateral) && !tesla_stock_in_control() &&
         (safety_get_ts_elapsed(microsecond_timer_get(), tesla_op_long_ts) <= TESLA_OWNERSHIP_US);
}

static bool tesla_is_op_long_standby(void) {
  uint32_t now = microsecond_timer_get();
  return tesla_op_long_standby && (tesla_long_owner == TESLA_LONG_SP) &&
         tesla_stock_acc_off && !tesla_stock_aeb && !tesla_stock_in_control() && !brake_pressed &&
         (safety_get_ts_elapsed(now, tesla_long_oem.ts) <= TESLA_OWNERSHIP_US) &&
         (safety_get_ts_elapsed(now, tesla_standby_ts) <= TESLA_OWNERSHIP_US);
}

static bool tesla_long_passthrough(void) {
  return tesla_eap_coexist ? (!tesla_is_op_long_owned() && !tesla_is_op_long_standby()) :
         (tesla_op_inactive() || tesla_autopark || tesla_maneuver_blocked() || tesla_stock_ap);
}

static void tesla_long_clear(uint8_t reason) {
  tesla_long_pending = TESLA_LONG_NONE;
  tesla_long_drain = false;
  tesla_long_refusal = reason;
}

static void tesla_long_reset(bool longitudinal) {
  tesla_longitudinal = longitudinal;
  tesla_long_owner = longitudinal ? TESLA_LONG_SP : TESLA_LONG_STOCK;
  tesla_long_clear(TESLA_LONG_OK);
  tesla_long_request_ts = 0U;
  tesla_long_drain_ts = 0U;
  tesla_long_oem = (TeslaLongFrame){0};
  tesla_long_forwarded = (TeslaLongFrame){0};
  tesla_long_sp = (TeslaLongFrame){0};
}

static TeslaLongFrame tesla_long_frame(const CANPacket_t *msg) {
  return (TeslaLongFrame){
    .ts = microsecond_timer_get(),
    .min = ((msg->data[5] & 0x0FU) << 5) | (msg->data[4] >> 3),
    .max = ((msg->data[6] & 0x1FU) << 4) | (msg->data[5] >> 4),
    .counter = msg->data[6] >> 5,
    .acc_state = msg->data[1] >> 4,
    .valid = true,
  };
}

static bool tesla_long_envelope(const TeslaLongFrame *a, const TeslaLongFrame *b) {
  return a->valid && b->valid && (a->min <= a->max) && (b->min <= b->max) &&
         (a->max < 511) && (b->max < 511) &&
         (SAFETY_ABS(a->min - b->min) <= 5) && (SAFETY_ABS(a->max - b->max) <= 5);
}

static uint8_t tesla_long_gate(uint8_t target) {
  uint8_t reason = TESLA_LONG_OK;
  uint32_t now = microsecond_timer_get();
  if (current_safety_mode != SAFETY_TESLA) {
    reason = TESLA_LONG_MODE;
  } else if (!tesla_longitudinal) {
    reason = TESLA_LONG_NOT_CAPABLE;
  } else if (relay_malfunction) {
    reason = TESLA_LONG_RELAY;
  } else if (tesla_maneuver_blocked() || (tesla_eap_coexist && tesla_stock_in_control())) {
    reason = TESLA_LONG_AUTOPARK;
  } else if (!cruise_engaged_prev) {
    reason = TESLA_LONG_DISENGAGED;
  } else if (!vehicle_moving) {
    reason = TESLA_LONG_STANDSTILL;
  } else if (tesla_stock_aeb) {
    reason = TESLA_LONG_AEB;
  } else if (gas_pressed) {
    reason = TESLA_LONG_GAS;
  } else if (brake_pressed) {
    reason = TESLA_LONG_BRAKE;
  } else if (tesla_autopark_prev || tesla_autopark || tesla_maneuver_blocked()) {
    reason = TESLA_LONG_AUTOPARK;
  } else {
    for (int i = 0; i < current_safety_config.rx_checks_len; i++) {
      const RxCheck *check = &current_safety_config.rx_checks[i];
      const CanMsgCheck *m = &check->msg[check->status.index];
      const RxStatus *s = &check->status;
      uint32_t max_age = SAFETY_MAX(100000U, 2000000U / m->frequency);
      if (!s->msg_seen || !s->valid_checksum || !s->valid_quality_flag ||
          (s->wrong_counters >= MAX_WRONG_COUNTERS) || s->lagging ||
          (!m->ignore_frequency_check && (safety_get_ts_elapsed(now, s->last_timestamp) > max_age))) {
        reason = TESLA_LONG_RX_INVALID;
      }
    }
    if (reason == TESLA_LONG_OK) {
      if (!tesla_long_oem.valid || (safety_get_ts_elapsed(now, tesla_long_oem.ts) > TESLA_LONG_FRESH_US)) {
        reason = TESLA_LONG_OEM_STALE;
      } else if ((target == TESLA_LONG_STOCK) && (tesla_long_oem.acc_state != 3U) && (tesla_long_oem.acc_state != 4U)) {
        reason = TESLA_LONG_OEM_INACTIVE;
      } else if ((target == TESLA_LONG_STOCK) && !tesla_long_drain &&
                 (!tesla_long_sp.valid || (safety_get_ts_elapsed(now, tesla_long_sp.ts) > TESLA_LONG_FRESH_US))) {
        reason = TESLA_LONG_SP_STALE;
      } else {
      }
    }
  }
  return reason;
}

static void tesla_long_update(void) {
  if (tesla_long_pending != TESLA_LONG_NONE) {
    uint32_t now = microsecond_timer_get();
    uint8_t reason;
    if (safety_get_ts_elapsed(now, tesla_long_request_ts) >= TESLA_LONG_PENDING_US) {
      reason = TESLA_LONG_DEADLINE;
    } else if (tesla_long_drain && (safety_get_ts_elapsed(now, tesla_long_drain_ts) >= TESLA_LONG_DRAIN_US)) {
      reason = TESLA_LONG_DRAIN_TIMEOUT;
    } else {
      reason = tesla_long_gate(tesla_long_pending);
    }
    if (reason != TESLA_LONG_OK) {
      tesla_long_clear(reason);
    }
  }
}

// Called after validated RX, before queue admission, with interrupts masked.
static int tesla_long_route(const CANPacket_t *msg, bool valid, bool tx_available) {
  int bus_fwd = -1;
  if (tesla_stock_aeb) {
    tesla_long_clear(TESLA_LONG_AEB);
    bus_fwd = 0;
  } else if (tesla_long_passthrough() && !(tesla_eap_coexist && (tesla_long_owner == TESLA_LONG_STOCK) &&
                                          controls_allowed && !tesla_stock_in_control())) {
    if (tesla_long_pending != TESLA_LONG_NONE) {
      tesla_long_clear(tesla_maneuver_blocked() ? TESLA_LONG_AUTOPARK : TESLA_LONG_DISENGAGED);
    }
    bus_fwd = 0;
    // Do not change the owner or seed a new G8 handoff from parking frames.
  } else if (tesla_long_owner == TESLA_LONG_STOCK) {
    bus_fwd = 0;
    if (valid && tx_available) {
      tesla_long_forwarded = tesla_long_oem;
    }
  } else if ((tesla_long_pending == TESLA_LONG_STOCK) && valid) {
    TeslaLongFrame frame = tesla_long_frame(msg);
    if (tesla_long_drain) {
      uint32_t gap = safety_get_ts_elapsed(frame.ts, tesla_long_sp.ts);
      if (frame.counter != ((tesla_long_sp.counter + 1U) % 8U)) {
        tesla_long_clear(TESLA_LONG_COUNTER);
      } else if (!tesla_long_envelope(&frame, &tesla_long_sp)) {
        tesla_long_clear(TESLA_LONG_ENVELOPE);
      } else if ((gap < TESLA_LONG_MIN_GAP_US) || (gap > TESLA_LONG_MAX_GAP_US)) {
        tesla_long_clear(TESLA_LONG_SP_STALE);
      } else if (tx_available) {
        tesla_long_owner = TESLA_LONG_STOCK;
        tesla_op_long_owned = false;
        tesla_op_long_standby = false;
        tesla_long_clear(TESLA_LONG_OK);
        tesla_long_forwarded = frame;
        bus_fwd = 0;
      } else {
      }
    } else if (frame.counter == tesla_long_sp.counter) {
      if (!tesla_long_envelope(&frame, &tesla_long_sp)) {
        tesla_long_clear(TESLA_LONG_ENVELOPE);
      } else {
        tesla_long_drain = true;
        tesla_long_drain_ts = frame.ts;
      }
    } else {
    }
  } else {
  }
  return (tx_available && !relay_malfunction && !current_safety_config.disable_forwarding) ? bus_fwd : -1;
}

static uint8_t tesla_get_counter(const CANPacket_t *msg) {
  uint8_t cnt = 0;
  if (msg->addr == 0x2b9U) {
    // Signal: DAS_controlCounter
    cnt = msg->data[6] >> 5;
  }
  if (msg->addr == 0x488U) {
    // Signal: DAS_steeringControlCounter
    cnt = msg->data[2] & 0x0FU;
  }
  if ((msg->addr == 0x257U) || (msg->addr == 0x118U) || (msg->addr == 0x145U) || (msg->addr == 0x286U) || (msg->addr == 0x311U)) {
    // Signal: DI_speedCounter, DI_systemStatusCounter, ESP_statusCounter, DI_locStatusCounter, UI_warningCounter
    cnt = msg->data[1] & 0x0FU;
  }
  if (msg->addr == 0x155U) {
    // Signal: ESP_wheelRotationCounter
    cnt = msg->data[6] >> 4;
  }
  if (msg->addr == 0x370U) {
    // Signal: EPAS3S_sysStatusCounter
    cnt = msg->data[6] & 0x0FU;
  }
  return cnt;
}

static int _tesla_get_checksum_byte(const int addr) {
  int checksum_byte = -1;
  if ((addr == 0x370) || (addr == 0x2b9) || (addr == 0x155)) {
    // Signal: EPAS3S_sysStatusChecksum, DAS_controlChecksum, ESP_wheelRotationChecksum
    checksum_byte = 7;
  }
  if (addr == 0x488) {
    // Signal: DAS_steeringControlChecksum
    checksum_byte = 3;
  }
  if ((addr == 0x257) || (addr == 0x118) || (addr == 0x145) || (addr == 0x286) || (addr == 0x311)) {
    // Signal: DI_speedChecksum, DI_systemStatusChecksum, ESP_statusChecksum, DI_locStatusChecksum, UI_warningChecksum
    checksum_byte = 0;
  }
  return checksum_byte;
}

static uint32_t tesla_get_checksum(const CANPacket_t *msg) {
  uint8_t chksum = 0;
  int checksum_byte = _tesla_get_checksum_byte(msg->addr);
  if (checksum_byte != -1) {
    chksum = msg->data[checksum_byte];
  }
  return chksum;
}

static uint32_t tesla_compute_checksum(const CANPacket_t *msg) {
  uint8_t chksum = 0;
  int checksum_byte = _tesla_get_checksum_byte(msg->addr);

  if (checksum_byte != -1) {
    chksum = (uint8_t)((msg->addr & 0xFFU) + ((msg->addr >> 8) & 0xFFU));
    int len = GET_LEN(msg);
    for (int i = 0; i < len; i++) {
      if (i != checksum_byte) {
        chksum += msg->data[i];
      }
    }
  }
  return chksum;
}

static uint8_t tesla_crc8_j1850(const uint8_t *data, uint8_t len) {
  uint8_t crc = 0xFFU;
  for (uint8_t i = 0U; i < len; i++) {
    crc ^= data[i];
    for (uint8_t bit = 0U; bit < 8U; bit++) {
      const uint8_t poly = ((crc & 0x80U) != 0U) ? 0x1DU : 0U;
      crc = (uint8_t)((crc << 1U) ^ poly);
    }
  }
  return (uint8_t)(crc ^ 0xFFU);
}

static void tesla_fwd_modify_hook(CANPacket_t *msg) {
  if (tesla_eap_coexist && !tesla_stock_in_control() && (msg->bus == 0U) && (msg->extended == 0U) &&
      (GET_LEN(msg) == 8U) && tesla_should_mask_epas_eac()) {
    // OEM DAS/APS should see available EPAS during OP steering. Preserve faults and bad frames.
    if ((msg->addr == 0x370U) && ((msg->data[6] >> 5) == 2U) && ((msg->data[2] >> 4) == 0U) &&
        (((msg->data[0] >> 2) & 0x01U) == 0U) && (tesla_get_checksum(msg) == tesla_compute_checksum(msg))) {
      msg->data[6] = (uint8_t)((msg->data[6] & 0x1FU) | 0x20U);
      msg->data[7] = (uint8_t)tesla_compute_checksum(msg);
    } else if ((msg->addr == 0x031U) && ((msg->data[1] & 0xF0U) == 0x70U) && (msg->data[7] == 0x21U) &&
               (msg->data[0] == tesla_crc8_j1850(&msg->data[1], 7U))) {
      msg->data[1] = (uint8_t)((msg->data[1] & 0x0FU) | 0x50U);
      msg->data[7] = 0x10U;
      msg->data[0] = tesla_crc8_j1850(&msg->data[1], 7U);
    } else {
    }
  }
}

static bool tesla_get_quality_flag_valid(const CANPacket_t *msg) {
  bool valid = false;
  if (msg->addr == 0x155U) {
    valid = (msg->data[5] & 0x1U) == 0x1U;  // ESP_wheelSpeedsQF
  }
  if (msg->addr == 0x145U) {
    int user_brake_status = (msg->data[3] >> 5) & 0x03U;
    valid = (user_brake_status != 0) && (user_brake_status != 3);  // ESP_driverBrakeApply=NotInit_orOff, Faulty_SNA
  }
  return valid;
}

static int tesla_get_steer_ctrl_type(const int ctrl_type) {
  // Returns ANGLE_CONTROL-equivalent control type for FSD 14
  int steer_ctrl_type = ctrl_type;
  if (tesla_fsd_14) {
    if (ctrl_type == 1) {
      steer_ctrl_type = 2;
    } else if (ctrl_type == 2) {
      steer_ctrl_type = 1;
    } else {
    }
  }
  return steer_ctrl_type;
}

static void tesla_rx_hook(const CANPacket_t *msg) {
  // Steering angle: (0.1 * val) - 819.2 in deg.
  if (msg_matches(msg, 0x370U, 0U)) {
    // Store it 1/10 deg to match steering request
    const int angle_meas_new = (((msg->data[4] & 0x3FU) << 8) | msg->data[5]) - 8192U;
    update_sample(&angle_meas, angle_meas_new);
    if (tesla_eap_coexist && !tesla_is_op_lat_owned()) {
      // No idle steering TX to seed the rate limiter while stock owns steering.
      desired_angle_last = SAFETY_CLAMP(angle_meas_new, -3600, 3600);
    }

    const int hands_on_level = msg->data[4] >> 6;  // EPAS3S_handsOnLevel
    const int eac_status = msg->data[6] >> 5;  // EPAS3S_eacStatus
    const int eac_error_code = msg->data[2] >> 4;  // EPAS3S_eacErrorCode

    // Disengage on normal user override, or if high angle rate fault from user overriding extremely quickly
    tesla_driver_steering_disengage = (hands_on_level >= 3) || ((eac_status == 0) && (eac_error_code == 9));
    steering_disengage = tesla_driver_steering_disengage || tesla_maneuver_blocked();
  }

  if (msg_matches(msg, 0x3DFU, 1U)) {
    if (tesla_mads_screen_button_fingers != 0U) {
      mads_button_press = (msg->data[3] == tesla_mads_screen_button_fingers) ? MADS_BUTTON_PRESSED : MADS_BUTTON_NOT_PRESSED;
    }
  }

  // Vehicle speed (DI_speed)
  if (msg_matches(msg, 0x257U, 0U)) {
    // Vehicle speed: ((val * 0.08) - 40) / MS_TO_KPH
    float speed = ((((msg->data[2] << 4) | (msg->data[1] >> 4)) * 0.08) - 40.) * KPH_TO_MS;
    UPDATE_VEHICLE_SPEED(speed);
  }

  // 2nd vehicle speed (ESP_B)
  if (msg_matches(msg, 0x155U, 0U)) {
    // Disable controls if speeds from DI (Drive Inverter) and ESP ECUs are too far apart.
    float esp_speed = (((msg->data[6] & 0x0FU) << 6) | (msg->data[5] >> 2)) * 0.5 * KPH_TO_MS;
    speed_mismatch_check(esp_speed);
  }

  // Gas pressed
  if (msg_matches(msg, 0x118U, 0U)) {
    gas_pressed = (msg->data[4] != 0U);
  }

  // Brake pressed
  if (msg_matches(msg, 0x145U, 0U)) {
    brake_pressed = ((msg->data[3] >> 5) & 0x03U) == 2U;
  }

  // Cruise and Autopark/Summon state
  if (msg_matches(msg, 0x286U, 0U)) {
    // Autopark state
    int autopark_state = (msg->data[3] >> 1) & 0x0FU;  // DI_autoparkState
    bool tesla_autopark_now = (autopark_state == 2) ||  // STARTED
                              (autopark_state == 3) ||  // ACTIVE
                              (autopark_state == 4) ||  // COMPLETE
                              (autopark_state == 5) ||  // PAUSED
                              (autopark_state == 7) ||  // RESUMED
                              (autopark_state == 9);    // SELFPARK_STARTED

    // Legacy Summon requires a qualified rise. In coexist mode explicit DI
    // parking also wins if the cruise edge preceded the parking sample.
    if (tesla_autopark_now && (tesla_eap_coexist || (!tesla_autopark_prev && !cruise_engaged_prev))) {
      tesla_autopark = true;
    }
    if (!tesla_autopark_now) {
      tesla_autopark = false;
    }
    tesla_autopark_prev = tesla_autopark_now;
    tesla_maneuver_summon = tesla_autopark_now;
    if (tesla_autopark) {
      tesla_maneuver_confirmed = true;
      tesla_maneuver_pending = false;
    }

    // Cruise state
    int cruise_state = (msg->data[1] >> 4) & 0x07U;
    bool cruise_engaged = (cruise_state == 2) ||  // ENABLED
                          (cruise_state == 3) ||  // STANDSTILL
                          (cruise_state == 4) ||  // OVERRIDE
                          (cruise_state == 6) ||  // PRE_FAULT
                          (cruise_state == 7);    // PRE_CANCEL
    uint32_t now = microsecond_timer_get();
    if (!cruise_engaged) {
      tesla_maneuver_pending = false;
    } else if (!tesla_maneuver_cruise && tesla_maneuver_candidate && !tesla_maneuver_confirmed) {
      tesla_maneuver_pending = !(gas_pressed || brake_pressed);
      tesla_maneuver_pending_ts = now;
    } else {
    }
    tesla_maneuver_cruise = cruise_engaged;
    tesla_maneuver_cruise_ts = now;
    tesla_maneuver_di_seen = true;
    tesla_maneuver_permissions(true);
  }

  if (msg_matches(msg, 0x155U, 0U)) {
    vehicle_moving = !GET_BIT(msg, 41U);  // ESP_vehicleStandstillSts
  }

  // DAS_control
  if (msg_matches(msg, 0x2b9U, 2U)) {
    // "AEB_ACTIVE"
    tesla_stock_aeb = (msg->data[2] & 0x03U) == 1U;
    tesla_long_oem = tesla_long_frame(msg);
    tesla_stock_acc_off = tesla_long_oem.acc_state == 0U;
    if (!tesla_stock_acc_off || tesla_stock_aeb) {
      tesla_op_long_standby = false;
    }
  }

  // DAS_steeringControl
  if (msg_matches(msg, 0x488U, 2U)) {
    int steering_control_type = msg->data[2] >> 5;  // DAS_steeringControlType
    bool active = steering_control_type != 0;
    uint32_t now = microsecond_timer_get();
    if (active && !tesla_maneuver_steer && tesla_op_inactive() && !tesla_maneuver_blocked() && !tesla_stock_ap_active) {
      tesla_maneuver_candidate = true;
      tesla_maneuver_started = now;
    }
    bool clear = tesla_maneuver_blocked() && !active && !tesla_maneuver_cruise && !tesla_maneuver_summon &&
                 !tesla_maneuver_request && tesla_maneuver_di_seen &&
                 (safety_get_ts_elapsed(now, tesla_maneuver_cruise_ts) <= 200000U) &&
                 (!tesla_maneuver_confirmed || !tesla_maneuver_status_seen ||
                  (safety_get_ts_elapsed(now, tesla_maneuver_status_ts) <= 1000000U));
    if (clear) {
      if (!tesla_maneuver_clearing || (safety_get_ts_elapsed(now, tesla_maneuver_steer_ts) > 60000U)) {
        tesla_maneuver_clearing = true;
        tesla_maneuver_clear_ts = now;
      }
      if (safety_get_ts_elapsed(now, tesla_maneuver_clear_ts) >= 200000U) {
        tesla_maneuver_candidate = false;
        tesla_maneuver_confirmed = false;
        tesla_maneuver_pending = false;
      }
    } else {
      tesla_maneuver_clearing = false;
    }
    tesla_maneuver_steer = active;
    tesla_maneuver_steer_ts = now;

    bool tesla_stock_lkas_now = steering_control_type == tesla_get_steer_ctrl_type(2);  // "LANE_KEEP_ASSIST"

    // Only consider rising edges while controls are not allowed
    if (tesla_stock_lkas_now && !tesla_stock_lkas_prev && !(controls_allowed || controls_allowed_lateral)) {
      tesla_stock_lkas = true;
    }
    if (!tesla_stock_lkas_now) {
      tesla_stock_lkas = false;
    }
    tesla_stock_lkas_prev = tesla_stock_lkas_now;
    if (tesla_eap_coexist) {
      tesla_stock_lkas = active;
    }
    tesla_maneuver_permissions(false);
  }
  if (gas_pressed || brake_pressed) {
    tesla_maneuver_pending = false;
  }
}

static bool tesla_tx_hook(const CANPacket_t *msg) {
  const AngleSteeringLimits TESLA_STEERING_LIMITS = {
    .max_angle = 3600,  // 360 deg, EPAS faults above this
    .angle_deg_to_can = 10,
    .frequency = 50U,
  };

  // NOTE: based off TESLA_MODEL_Y to match openpilot
  const AngleSteeringParams TESLA_STEERING_PARAMS = {
    .slip_factor = -0.000580374383851451,  // calc_slip_factor(VM)
    .steer_ratio = 12.,
    .wheelbase = 2.89,
  };

  const LongitudinalLimits TESLA_LONG_LIMITS = {
    .max_accel = 425,       // 2 m/s^2
    .min_accel = 288,       // -3.48 m/s^2
    .inactive_accel = 375,  // 0. m/s^2
  };

  bool tx = true;
  bool violation = false;
  bool cancel = false;
  bool claim = false;
  bool standby = false;
  bool steer_control_enabled = false;
  if (tesla_eap_coexist && (tesla_stock_in_control() || relay_malfunction || (msg->extended != 0U))) {
    violation = true;
  }
  if (tesla_eap_coexist && (msg->addr == 0x27dU) && !tesla_is_op_lat_owned()) {
    violation = true;
  }

  // Don't send any messages when Autopark is active
  if (tesla_autopark || tesla_maneuver_blocked()) {
    violation = true;
  }

  // Stock AP mode: the stock system owns 0x488, 0x2B9 and 0x27D
  if (tesla_stock_ap) {
    violation = true;
  }

  // Steering control: (0.1 * val) - 1638.35 in deg.
  if (msg->addr == 0x488U) {
    // We use 1/10 deg as a unit here
    int raw_angle_can = ((msg->data[0] & 0x7FU) << 8) | msg->data[1];
    int desired_angle = raw_angle_can - 16384;
    int steer_control_type = msg->data[2] >> 5;
    const int angle_ctrl_type = tesla_get_steer_ctrl_type(1);
    const int lkas_ctrl_type = tesla_get_steer_ctrl_type(2);
    steer_control_enabled = (steer_control_type == angle_ctrl_type) ||  // ANGLE_CONTROL
                            (steer_control_type == lkas_ctrl_type);     // LANE_KEEP_ASSIST

    if (steer_angle_cmd_checks_vm(desired_angle, steer_control_enabled, TESLA_STEERING_LIMITS, TESLA_STEERING_PARAMS)) {
      violation = true;
    }

    bool valid_steer_control_type = (steer_control_type == 0) ||                // NONE
                                    (steer_control_type == angle_ctrl_type) ||  // ANGLE_CONTROL
                                    (steer_control_type == lkas_ctrl_type);     // LANE_KEEP_ASSIST
    if (!valid_steer_control_type) {
      violation = true;
    }

    if (tesla_eap_coexist) {
      // NONE may maintain continuity only after a validated OP command.
      claim = (controls_allowed || controls_allowed_lateral) && (steer_control_enabled || tesla_is_op_lat_owned());
      violation |= !claim || (tesla_get_checksum(msg) != tesla_compute_checksum(msg));
    }
    if (tesla_stock_lkas) {
      // Don't allow any steering commands when stock LKAS is active
      violation = true;
    }
  }

  // DAS_control: longitudinal control message
  if (msg->addr == 0x2b9U) {
    // No AEB events may be sent by openpilot
    int aeb_event = msg->data[2] & 0x03U;
    if (aeb_event != 0) {
      violation = true;
    }

    // Don't send long/cancel messages when the stock AEB system is active
    if (tesla_stock_aeb) {
      violation = true;
    }

    int raw_accel_max = ((msg->data[6] & 0x1FU) << 4) | (msg->data[5] >> 4);
    int raw_accel_min = ((msg->data[5] & 0x0FU) << 5) | (msg->data[4] >> 3);
    int acc_state = msg->data[1] >> 4;
    cancel = (acc_state == 13) && (raw_accel_max == TESLA_LONG_LIMITS.inactive_accel) &&
             (raw_accel_min == TESLA_LONG_LIMITS.inactive_accel);

    if (tesla_eap_coexist && !cancel) {
      bool neutral = (raw_accel_max == TESLA_LONG_LIMITS.inactive_accel) &&
                     (raw_accel_min == TESLA_LONG_LIMITS.inactive_accel) && (acc_state == 4);
      // The raw DI edge can enable Panda before the host's 400 ms debounce ends.
      // Once OP owns either axis, keep refreshing active longitudinal ownership instead of standby.
      standby = neutral && !tesla_is_op_lat_owned() && !tesla_is_op_long_owned() &&
                tesla_stock_acc_off && (tesla_long_owner == TESLA_LONG_SP) &&
                (safety_get_ts_elapsed(microsecond_timer_get(), tesla_long_oem.ts) <= TESLA_OWNERSHIP_US) &&
                !tesla_stock_in_control() && !tesla_stock_aeb && !brake_pressed;
      bool mads_ready = neutral && controls_allowed_lateral && tesla_is_op_lat_owned() && (tesla_long_owner == TESLA_LONG_SP);
      claim = (controls_allowed && (acc_state == 4)) || mads_ready;
      violation |= !claim && !standby;
    }
    if (tesla_longitudinal) {
      // Prevent both acceleration from being negative, as this could cause the car to reverse after coming to standstill
      if ((raw_accel_max < TESLA_LONG_LIMITS.inactive_accel) && (raw_accel_min < TESLA_LONG_LIMITS.inactive_accel)) {
        violation = true;
      }

      // Don't allow any acceleration limits above the safety limits
      violation |= longitudinal_accel_checks(raw_accel_max, TESLA_LONG_LIMITS);
      violation |= longitudinal_accel_checks(raw_accel_min, TESLA_LONG_LIMITS);
    } else {
      violation |= !cancel;
    }
  }

  if ((msg->addr == 0x2b9U) && tesla_longitudinal) {
    TeslaLongFrame frame = tesla_long_frame(msg);
    if (tesla_long_drain || relay_malfunction || (msg->extended != 0U) ||
        (tesla_get_checksum(msg) != tesla_compute_checksum(msg))) {
      violation = true;
    }
    if (tesla_long_owner == TESLA_LONG_STOCK) {
      tx = cancel;
      if (cancel && !violation && (tesla_long_pending == TESLA_LONG_SP)) {
        tesla_long_clear(TESLA_LONG_DISENGAGED);
      }
      if ((tesla_long_pending == TESLA_LONG_SP) && (frame.acc_state != 13U)) {
        uint32_t gap = safety_get_ts_elapsed(frame.ts, tesla_long_forwarded.ts);
        if (!tesla_long_envelope(&frame, &tesla_long_forwarded)) {
          tesla_long_clear(TESLA_LONG_ENVELOPE);
        } else if (violation) {
          tesla_long_clear(TESLA_LONG_LIMIT);
        } else if (tesla_long_forwarded.valid &&
                   (frame.counter == ((tesla_long_forwarded.counter + 1U) % 8U)) &&
                   (gap >= TESLA_LONG_MIN_GAP_US) && (gap <= TESLA_LONG_MAX_GAP_US)) {
          tesla_long_owner = TESLA_LONG_SP;
          tesla_long_clear(TESLA_LONG_OK);
          tx = true;
        } else {
        }
      }
    }
    if (tx && !violation && (tesla_long_owner == TESLA_LONG_SP)) {
      tesla_long_sp = frame;
    }
  }
  // Only a command admitted by all limits and the G8 handshake may take ownership.
  if (tesla_eap_coexist && tx && !violation) {
    if ((msg->addr == 0x488U) && claim) {
      tesla_op_lat_owned = true;
      tesla_op_lat_ts = microsecond_timer_get();
      if (steer_control_enabled) {
        tesla_op_steer_active = true;
        tesla_op_steer_active_ts = tesla_op_lat_ts;
      }
    } else if (standby) {
      tesla_op_long_standby = true;
      tesla_standby_ts = microsecond_timer_get();
    } else if (claim) {
      tesla_op_long_owned = true;
      tesla_op_long_ts = microsecond_timer_get();
      tesla_op_long_standby = false;
    } else if (cancel) {
      tesla_op_long_standby = false;
      tesla_op_long_owned = false;
    } else {
    }
  }
  return tx && !violation;
}

static bool tesla_fwd_hook(int bus_num, int addr) {
  bool block_msg = false;

  bool passthrough = tesla_eap_coexist ? !tesla_is_op_lat_owned() : tesla_long_passthrough();
  if ((bus_num == 2) && !passthrough) {
    if (!tesla_autopark) {
      // APS_eacMonitor
      if (addr == 0x27d) {
        block_msg = true;
      }

      // DAS_steeringControl
      if ((addr == 0x488) && !tesla_stock_lkas) {
        block_msg = true;
      }

    }
  }

  if ((bus_num == 2) && (addr == 0x2b9) && (tesla_long_owner == TESLA_LONG_SP) && !tesla_stock_aeb && !tesla_long_passthrough()) {
    block_msg = true;
  }
  return block_msg;
}

static safety_config tesla_init(uint16_t param) {
  static const CanMsg TESLA_M3_Y_TX_MSGS[] = {
    {0x488, 0, 4, .check_relay = true, .disable_static_blocking = true},   // DAS_steeringControl
    {0x2b9, 0, 8, .check_relay = false},                                   // DAS_control (for cancel)
    {0x27D, 0, 3, .check_relay = true, .disable_static_blocking = true},   // APS_eacMonitor
  };

  static const CanMsg TESLA_M3_Y_LONG_TX_MSGS[] = {
    {0x488, 0, 4, .check_relay = true, .disable_static_blocking = true},  // DAS_steeringControl
    {0x2b9, 0, 8, .check_relay = true, .disable_static_blocking = true},  // DAS_control
    {0x27D, 0, 3, .check_relay = true, .disable_static_blocking = true},  // APS_eacMonitor
  };

  const uint16_t TESLA_FLAG_FSD_14 = 2;
  tesla_fsd_14 = GET_FLAG(param, TESLA_FLAG_FSD_14);

  const uint16_t TESLA_FLAG_LONGITUDINAL_CONTROL = 1;
  tesla_long_reset(GET_FLAG(param, TESLA_FLAG_LONGITUDINAL_CONTROL));

  const uint16_t TESLA_PARAM_SP_VEHICLE_BUS = 1;
  const uint16_t TESLA_PARAM_SP_MADS_SCREEN_BUTTON_3_FINGER = 2;
  const uint16_t TESLA_PARAM_SP_MADS_SCREEN_BUTTON_4_FINGER = 4;
  const uint16_t TESLA_PARAM_SP_MADS_SCREEN_BUTTON_5_FINGER = 8;
  const uint16_t TESLA_PARAM_SP_STOCK_AP = 16;
  const uint16_t TESLA_PARAM_SP_EAP_COEXIST = 32;

  tesla_has_vehicle_bus = GET_FLAG(current_safety_param_sp, TESLA_PARAM_SP_VEHICLE_BUS);
  tesla_stock_ap = GET_FLAG(current_safety_param_sp, TESLA_PARAM_SP_STOCK_AP);

  if (GET_FLAG(current_safety_param_sp, TESLA_PARAM_SP_MADS_SCREEN_BUTTON_3_FINGER)) {
    tesla_mads_screen_button_fingers = 3U;
  } else if (GET_FLAG(current_safety_param_sp, TESLA_PARAM_SP_MADS_SCREEN_BUTTON_4_FINGER)) {
    tesla_mads_screen_button_fingers = 4U;
  } else if (GET_FLAG(current_safety_param_sp, TESLA_PARAM_SP_MADS_SCREEN_BUTTON_5_FINGER)) {
    tesla_mads_screen_button_fingers = 5U;
  } else {
    tesla_mads_screen_button_fingers = 0U;
  }

  tesla_eap_coexist = GET_FLAG(current_safety_param_sp, TESLA_PARAM_SP_EAP_COEXIST) && !tesla_stock_ap;
  tesla_stock_ap_active = false;
  tesla_stock_acc_off = false;
  tesla_op_lat_owned = false;
  tesla_op_long_owned = false;
  tesla_op_long_standby = false;
  tesla_op_steer_active = false;
  tesla_stock_aeb = false;
  tesla_stock_lkas = false;
  tesla_stock_lkas_prev = false;
  tesla_maneuver_reset();
  // we need to assume Autopark/Summon on startup since DI_state is a low freq msg.
  // this is so that we don't fault if starting while these systems are active
  tesla_autopark = true;
  tesla_autopark_prev = false;

  static RxCheck tesla_model3_y_rx_checks[] = {
    TESLA_COMMON_RX_CHECKS
  };

  static RxCheck tesla_model3_y_vehicle_bus_rx_checks[] = {
    TESLA_COMMON_RX_CHECKS
    TESLA_VEHICLE_BUS_ADDR_CHECK
  };

  safety_config ret;
  if (tesla_longitudinal) {
    SET_TX_MSGS(TESLA_M3_Y_LONG_TX_MSGS, ret);
  } else {
    SET_TX_MSGS(TESLA_M3_Y_TX_MSGS, ret);
  }

  if (tesla_has_vehicle_bus) {
    SET_RX_CHECKS(tesla_model3_y_vehicle_bus_rx_checks, ret);
  } else {
    SET_RX_CHECKS(tesla_model3_y_rx_checks, ret);
  }
  return ret;
}

const safety_hooks tesla_hooks = {
  .init = tesla_init,
  .rx = tesla_rx_hook,
  .tx = tesla_tx_hook,
  .fwd = tesla_fwd_hook,
  .get_counter = tesla_get_counter,
  .get_checksum = tesla_get_checksum,
  .compute_checksum = tesla_compute_checksum,
  .get_quality_flag_valid = tesla_get_quality_flag_valid,
};
