#include "levoit_humidifier.h"

#include <algorithm>

#include "esphome/core/log.h"

namespace esphome::levoit_humidifier {

static const char *const TAG = "levoit_humidifier";

void LevoitPowerSwitch::write_state(bool state) {
  this->parent_->set_power_requested(state);
}

void LevoitDisplaySwitch::write_state(bool state) {
  this->parent_->set_display_requested(state);
}

void LevoitAutoStopSwitch::write_state(bool state) {
  this->parent_->set_auto_stop_requested(state);
}

void LevoitModeSelect::control(size_t index) {
  OperatingMode mode = OperatingMode::OFF;
  if (index == 1) {
    mode = OperatingMode::MANUAL;
  } else if (index == 2) {
    mode = OperatingMode::AUTO;
  }
  this->parent_->set_mode_requested(mode);
}

void LevoitTargetHumidityNumber::control(float value) {
  this->parent_->set_target_humidity_requested(static_cast<uint8_t>(value));
}

void LevoitManualIntensityNumber::control(float value) {
  this->parent_->set_manual_intensity_requested(static_cast<uint8_t>(value));
}

float LevoitHumidifier::get_setup_priority() const {
  return setup_priority::DATA;
}

void LevoitHumidifier::setup() {
  this->check_uart_settings(9600);
  this->set_rx_timeout(2);
  this->queue_status_query_();
  this->publish_control_states_(OperatingMode::OFF, false);
  if (this->packet_decode_failures_sensor_ != nullptr) {
    this->packet_decode_failures_sensor_->publish_state(0);
  }
}

void LevoitHumidifier::dump_config() {
  ESP_LOGCONFIG(TAG, "Levoit Humidifier");
  LOG_UPDATE_INTERVAL(this);
  LOG_SENSOR("  ", "Current Humidity", this->current_humidity_sensor_);
  LOG_SENSOR("  ", "Temperature", this->temperature_sensor_);
  LOG_TEXT_SENSOR("  ", "MCU Firmware Version",
                  this->mcu_firmware_version_text_sensor_);
  LOG_BINARY_SENSOR("  ", "Water Lacking", this->water_lacking_binary_sensor_);
  LOG_SWITCH("  ", "Power", this->power_switch_);
  LOG_SWITCH("  ", "Display", this->display_switch_);
  LOG_SWITCH("  ", "Auto Stop", this->auto_stop_switch_);
  LOG_SELECT("  ", "Mode", this->mode_select_);
  LOG_NUMBER("  ", "Target Humidity", this->target_humidity_number_);
  LOG_NUMBER("  ", "Manual Intensity", this->manual_intensity_number_);
  LOG_SENSOR("  ", "Packet Decode Failures",
             this->packet_decode_failures_sensor_);
}

void LevoitHumidifier::loop() {
  this->read_uart_();
  this->process_rx_buffer_();
  this->check_pending_timeout_();
  this->maybe_send_next_command_();
}

void LevoitHumidifier::update() { this->queue_status_query_(); }

void LevoitHumidifier::set_power_requested(bool enabled) {
  if (enabled) {
    this->set_mode_requested(this->last_non_off_mode_);
    return;
  }

  this->queue_command_(OPCODE_SET_POWER, {0x00});
  this->publish_control_states_(OperatingMode::OFF, true);
}

void LevoitHumidifier::set_display_requested(bool enabled) {
  this->queue_command_(OPCODE_SET_DISPLAY,
                       {static_cast<uint8_t>(enabled ? 0x64 : 0x00)});
  if (this->display_switch_ != nullptr) {
    this->display_switch_->publish_state(enabled);
  }
}

void LevoitHumidifier::set_auto_stop_requested(bool enabled) {
  this->desired_auto_stop_ = enabled;
  this->auto_stop_dirty_ = true;
  if (this->auto_stop_switch_ != nullptr) {
    this->auto_stop_switch_->publish_state(enabled);
  }

  if (this->current_mode_() != OperatingMode::AUTO) {
    ESP_LOGW(
        TAG,
        "Stored auto-stop=%s; it will be applied when auto mode is active.",
        enabled ? "on" : "off");
    return;
  }

  this->queue_auto_mode_commands_();
}

void LevoitHumidifier::set_target_humidity_requested(uint8_t target) {
  target = std::clamp<uint8_t>(target, 30, 80);
  this->desired_target_humidity_ = target;
  this->target_humidity_dirty_ = true;
  if (this->target_humidity_number_ != nullptr) {
    this->target_humidity_number_->publish_state(target);
  }

  if (this->current_mode_() != OperatingMode::AUTO) {
    ESP_LOGW(TAG,
             "Stored target humidity=%u; it will be applied when auto mode is "
             "active.",
             target);
    return;
  }

  this->queue_auto_mode_commands_();
}

void LevoitHumidifier::set_manual_intensity_requested(uint8_t level) {
  level = std::clamp<uint8_t>(level, 1, 9);
  this->desired_manual_intensity_ = level;
  this->manual_intensity_dirty_ = true;
  if (this->manual_intensity_number_ != nullptr) {
    this->manual_intensity_number_->publish_state(level);
  }

  if (this->current_mode_() != OperatingMode::MANUAL) {
    ESP_LOGW(TAG,
             "Stored manual intensity=%u; it will be applied when manual mode "
             "is active.",
             level);
    return;
  }

  this->queue_manual_mode_commands_();
}

void LevoitHumidifier::set_mode_requested(OperatingMode mode) {
  if (mode != OperatingMode::OFF) {
    this->last_non_off_mode_ = mode;
  }

  switch (mode) {
  case OperatingMode::OFF:
    this->queue_command_(OPCODE_SET_POWER, {0x00});
    break;
  case OperatingMode::MANUAL:
    this->queue_manual_mode_commands_();
    break;
  case OperatingMode::AUTO:
    this->queue_auto_mode_commands_();
    break;
  }

  this->publish_control_states_(mode, true);
}

void LevoitHumidifier::read_uart_() {
  while (this->available() > 0) {
    uint8_t byte;
    if (!this->read_byte(&byte)) {
      break;
    }
    this->rx_buffer_.push_back(byte);
  }
}

void LevoitHumidifier::process_rx_buffer_() {
  DecodedFrame frame;
  while (this->try_parse_frame_(frame)) {
    this->handle_frame_(frame);
  }
}

bool LevoitHumidifier::try_parse_frame_(DecodedFrame &frame) {
  while (!this->rx_buffer_.empty() && this->rx_buffer_.front() != SYNC_BYTE) {
    this->rx_buffer_.erase(this->rx_buffer_.begin());
    this->increment_decode_failures_("discarded byte before sync");
  }

  if (this->rx_buffer_.size() < HEADER_LENGTH) {
    return false;
  }

  const auto payload_length =
      static_cast<size_t>(this->rx_buffer_[3] | (this->rx_buffer_[4] << 8));
  if (payload_length > MAX_PAYLOAD_LENGTH) {
    this->rx_buffer_.erase(this->rx_buffer_.begin());
    this->increment_decode_failures_("payload too large");
    return !this->rx_buffer_.empty();
  }

  const auto frame_length = HEADER_LENGTH + payload_length;
  if (this->rx_buffer_.size() < frame_length) {
    return false;
  }

  frame.flags = this->rx_buffer_[1];
  frame.sequence = this->rx_buffer_[2];
  frame.payload.assign(this->rx_buffer_.begin() + HEADER_LENGTH,
                       this->rx_buffer_.begin() + frame_length);

  const auto checksum = this->rx_buffer_[5];
  const auto expected =
      this->compute_checksum_(frame.flags, frame.sequence, frame.payload);
  if ((frame.flags & 0x0F) != FLAG_KIND) {
    this->rx_buffer_.erase(this->rx_buffer_.begin(),
                           this->rx_buffer_.begin() + frame_length);
    this->increment_decode_failures_("unexpected frame kind");
    return !this->rx_buffer_.empty();
  }
  if (checksum != expected) {
    this->rx_buffer_.erase(this->rx_buffer_.begin(),
                           this->rx_buffer_.begin() + frame_length);
    this->increment_decode_failures_("checksum mismatch");
    return !this->rx_buffer_.empty();
  }

  this->rx_buffer_.erase(this->rx_buffer_.begin(),
                         this->rx_buffer_.begin() + frame_length);
  return true;
}

bool LevoitHumidifier::parse_app_payload_(const std::vector<uint8_t> &payload,
                                          uint16_t &opcode, uint8_t &status,
                                          std::vector<uint8_t> &body) const {
  if (payload.size() < 4) {
    return false;
  }

  opcode = static_cast<uint16_t>(payload[1] | (payload[2] << 8));
  status = payload[3];
  body.assign(payload.begin() + 4, payload.end());
  return true;
}

void LevoitHumidifier::handle_frame_(const DecodedFrame &frame) {
  uint16_t opcode = 0;
  uint8_t app_status = 0;
  std::vector<uint8_t> body;
  const bool app_valid =
      this->parse_app_payload_(frame.payload, opcode, app_status, body);
  if (!app_valid) {
    this->increment_decode_failures_("application payload too short");
  }

  if ((frame.flags & FLAG_ACK) == 0 &&
      (frame.flags & FLAG_ACK_REQUESTED) != 0) {
    this->maybe_send_transport_ack_(frame, opcode, app_valid);
  }

  if (!app_valid) {
    return;
  }

  if ((frame.flags & FLAG_ACK) != 0) {
    if (this->has_pending_ && frame.sequence == this->pending_.sequence) {
      if (app_status != 0) {
        ESP_LOGW(TAG,
                 "MCU returned non-zero app status 0x%02X for opcode 0x%04X",
                 app_status, opcode);
      }

      if (opcode == OPCODE_QUERY_STATUS && body.size() >= STATUS_LENGTH) {
        this->handle_status_body_(body);
      }

      const bool was_status_query =
          this->pending_.opcode == OPCODE_QUERY_STATUS;
      this->has_pending_ = false;
      if (!was_status_query) {
        this->queue_status_query_();
      }
      this->maybe_send_next_command_();
    } else {
      ESP_LOGW(TAG, "Ignored ACK for unknown sequence 0x%02X", frame.sequence);
    }
    return;
  }

  if (opcode == OPCODE_STATUS_UPDATE && body.size() >= STATUS_LENGTH) {
    this->handle_status_body_(body);
    return;
  }

  if (opcode == 0xD102 || opcode == 0xD103) {
    if (body.empty()) {
      this->increment_decode_failures_("button event missing state byte");
      return;
    }
    const uint8_t button_code = body[0];
    ESP_LOGD(TAG, "Received MCU button event opcode 0x%04X state=0x%02X",
             opcode, button_code);
    this->button_event_callback_.call(button_code);
    return;
  }

  ESP_LOGV(TAG, "Received opcode 0x%04X with %u-byte body", opcode,
           static_cast<unsigned>(body.size()));
}

void LevoitHumidifier::handle_status_body_(const std::vector<uint8_t> &body) {
  if (body.size() < STATUS_LENGTH) {
    this->increment_decode_failures_("short status body");
    return;
  }

  this->status_.version_patch = body[0];
  this->status_.version_minor = body[1];
  this->status_.version_major = body[2];
  this->status_.enabled = body[3] != 0;
  const bool raw_water_lacking = body[5] != 0;
  if (!this->have_water_lacking_state_ || this->status_.enabled ||
      raw_water_lacking) {
    this->status_.water_lacking = raw_water_lacking;
    this->have_water_lacking_state_ = true;
  }
  this->status_.auto_stop = body[6] != 0;
  this->status_.display_enabled = body[7] != 0;
  this->status_.target_humidity = std::clamp<uint8_t>(body[9], 30, 80);
  this->status_.current_humidity = body[10];
  this->status_.mode_raw = body[11];
  this->status_.mist_level = std::clamp<uint8_t>(body[12], 1, 9);
  this->status_.current_temperature = static_cast<int8_t>(body[13]);
  this->have_status_ = true;

  const auto mode = this->current_mode_();
  if (mode == OperatingMode::AUTO || !this->target_humidity_dirty_) {
    this->desired_target_humidity_ = this->status_.target_humidity;
    this->target_humidity_dirty_ = false;
  }
  if (mode == OperatingMode::AUTO || !this->auto_stop_dirty_) {
    this->desired_auto_stop_ = this->status_.auto_stop;
    this->auto_stop_dirty_ = false;
  }
  if (mode == OperatingMode::MANUAL || !this->manual_intensity_dirty_) {
    this->desired_manual_intensity_ = this->status_.mist_level;
    this->manual_intensity_dirty_ = false;
  }
  if (mode != OperatingMode::OFF) {
    this->last_non_off_mode_ = mode;
  }

  this->publish_state_();
}

void LevoitHumidifier::publish_state_() {
  if (this->mcu_firmware_version_text_sensor_ != nullptr) {
    this->mcu_firmware_version_text_sensor_->publish_state(
        this->mcu_firmware_version_string_());
  }
  if (this->current_humidity_sensor_ != nullptr) {
    this->current_humidity_sensor_->publish_state(
        this->status_.current_humidity);
  }
  if (this->temperature_sensor_ != nullptr) {
    this->temperature_sensor_->publish_state(this->status_.current_temperature);
  }
  if (this->water_lacking_binary_sensor_ != nullptr &&
      this->have_water_lacking_state_) {
    this->water_lacking_binary_sensor_->publish_state(
        this->status_.water_lacking);
  }

  this->publish_control_states_(this->current_mode_(), false);
}

std::string LevoitHumidifier::mcu_firmware_version_string_() const {
  return str_sprintf(
      "%u.%u.%02u", static_cast<unsigned>(this->status_.version_major),
      static_cast<unsigned>(this->status_.version_minor),
      static_cast<unsigned>(this->status_.version_patch));
}

void LevoitHumidifier::publish_control_states_(OperatingMode mode,
                                               bool optimistic) {
  (void)optimistic;
  if (this->power_switch_ != nullptr) {
    this->power_switch_->publish_state(mode != OperatingMode::OFF);
  }
  if (this->display_switch_ != nullptr) {
    this->display_switch_->publish_state(this->status_.display_enabled);
  }
  if (this->auto_stop_switch_ != nullptr) {
    this->auto_stop_switch_->publish_state(this->desired_auto_stop_);
  }
  if (this->mode_select_ != nullptr) {
    size_t index = 0;
    if (mode == OperatingMode::MANUAL) {
      index = 1;
    } else if (mode == OperatingMode::AUTO) {
      index = 2;
    }
    this->mode_select_->publish_state(index);
  }
  if (this->target_humidity_number_ != nullptr) {
    this->target_humidity_number_->publish_state(
        this->desired_target_humidity_);
  }
  if (this->manual_intensity_number_ != nullptr) {
    this->manual_intensity_number_->publish_state(
        this->desired_manual_intensity_);
  }
}

void LevoitHumidifier::increment_decode_failures_(const char *reason) {
  this->decode_failures_++;
  ESP_LOGW(TAG, "Packet decode failure #%u: %s",
           static_cast<unsigned>(this->decode_failures_), reason);
  if (this->packet_decode_failures_sensor_ != nullptr) {
    this->packet_decode_failures_sensor_->publish_state(this->decode_failures_);
  }
}

void LevoitHumidifier::maybe_send_transport_ack_(const DecodedFrame &frame,
                                                 uint16_t opcode,
                                                 bool app_valid) {
  if (!app_valid) {
    return;
  }
  auto payload = this->build_app_payload_(opcode, {});
  auto raw = this->build_frame_(FLAG_KIND | FLAG_ACK, frame.sequence, payload);
  this->write_array(raw);
}

void LevoitHumidifier::queue_status_query_() {
  if (this->has_pending_or_queued_query_()) {
    return;
  }
  this->queue_command_(OPCODE_QUERY_STATUS, {});
}

void LevoitHumidifier::queue_command_(uint16_t opcode,
                                      std::vector<uint8_t> body,
                                      bool ack_requested) {
  this->command_queue_.push_back(
      QueuedCommand{opcode, std::move(body), ack_requested});
  this->maybe_send_next_command_();
}

void LevoitHumidifier::maybe_send_next_command_() {
  if (this->has_pending_ || this->command_queue_.empty()) {
    return;
  }

  auto command = std::move(this->command_queue_.front());
  this->command_queue_.pop_front();
  this->pending_.sequence = this->next_sequence_++;
  this->pending_.opcode = command.opcode;
  this->pending_.payload =
      this->build_app_payload_(command.opcode, command.body);
  this->pending_.ack_requested = command.ack_requested;
  this->pending_.attempts = 0;
  this->pending_.last_send_ms = 0;
  this->has_pending_ = true;
  this->transmit_pending_(false);
}

void LevoitHumidifier::transmit_pending_(bool retry) {
  if (!this->has_pending_) {
    return;
  }

  const uint8_t flags =
      FLAG_KIND | (this->pending_.ack_requested ? FLAG_ACK_REQUESTED : 0);
  auto raw = this->build_frame_(flags, this->pending_.sequence,
                                this->pending_.payload);
  this->write_array(raw);
  this->pending_.attempts++;
  this->pending_.last_send_ms = millis();

  ESP_LOGD(TAG, "%s opcode 0x%04X seq=0x%02X attempt=%u",
           retry ? "Retried" : "Sent", this->pending_.opcode,
           this->pending_.sequence, this->pending_.attempts);
}

void LevoitHumidifier::check_pending_timeout_() {
  if (!this->has_pending_) {
    return;
  }

  const uint32_t now = millis();
  if ((now - this->pending_.last_send_ms) < 800) {
    return;
  }

  if (this->pending_.attempts >= 3) {
    ESP_LOGW(TAG, "Giving up on opcode 0x%04X after %u attempts",
             this->pending_.opcode, this->pending_.attempts);
    this->has_pending_ = false;
    this->queue_status_query_();
    return;
  }

  this->transmit_pending_(true);
}

bool LevoitHumidifier::has_pending_or_queued_query_() const {
  if (this->has_pending_ && this->pending_.opcode == OPCODE_QUERY_STATUS) {
    return true;
  }

  return std::any_of(this->command_queue_.begin(), this->command_queue_.end(),
                     [](const QueuedCommand &command) {
                       return command.opcode == OPCODE_QUERY_STATUS;
                     });
}

std::vector<uint8_t>
LevoitHumidifier::build_app_payload_(uint16_t opcode,
                                     const std::vector<uint8_t> &body) const {
  std::vector<uint8_t> payload;
  payload.reserve(4 + body.size());
  payload.push_back(0x01);
  payload.push_back(static_cast<uint8_t>(opcode & 0xFF));
  payload.push_back(static_cast<uint8_t>((opcode >> 8) & 0xFF));
  payload.push_back(0x00);
  payload.insert(payload.end(), body.begin(), body.end());
  return payload;
}

std::vector<uint8_t>
LevoitHumidifier::build_frame_(uint8_t flags, uint8_t sequence,
                               const std::vector<uint8_t> &payload) const {
  std::vector<uint8_t> frame;
  frame.reserve(HEADER_LENGTH + payload.size());
  frame.push_back(SYNC_BYTE);
  frame.push_back(flags);
  frame.push_back(sequence);
  frame.push_back(static_cast<uint8_t>(payload.size() & 0xFF));
  frame.push_back(static_cast<uint8_t>((payload.size() >> 8) & 0xFF));
  frame.push_back(this->compute_checksum_(flags, sequence, payload));
  frame.insert(frame.end(), payload.begin(), payload.end());
  return frame;
}

uint8_t
LevoitHumidifier::compute_checksum_(uint8_t flags, uint8_t sequence,
                                    const std::vector<uint8_t> &payload) const {
  const auto payload_length = static_cast<uint16_t>(payload.size());
  uint32_t total = SYNC_BYTE + flags + sequence + (payload_length & 0xFF) +
                   ((payload_length >> 8) & 0xFF);
  for (const auto byte : payload) {
    total += byte;
  }
  return static_cast<uint8_t>((0xFF - (total & 0xFF)) & 0xFF);
}

void LevoitHumidifier::queue_manual_mode_commands_() {
  if (!this->status_.enabled) {
    this->queue_command_(OPCODE_SET_POWER, {0x01});
  }
  this->queue_command_(OPCODE_SET_MANUAL_LEVEL,
                       {0x00, 0x01, this->desired_manual_intensity_});
}

void LevoitHumidifier::queue_auto_mode_commands_() {
  if (!this->status_.enabled) {
    this->queue_command_(OPCODE_SET_POWER, {0x01});
  }
  this->queue_command_(OPCODE_SET_TARGET_HUMIDITY,
                       {0x00, this->desired_target_humidity_});
  this->queue_command_(
      OPCODE_SET_AUTO_MODE,
      {static_cast<uint8_t>(this->desired_target_humidity_ - 3),
       static_cast<uint8_t>(this->desired_target_humidity_ + 3), 0x09, 0x05,
       0x01, static_cast<uint8_t>(this->desired_auto_stop_ ? 1 : 0)});
}

OperatingMode LevoitHumidifier::current_mode_() const {
  if (!this->have_status_ || !this->status_.enabled) {
    return OperatingMode::OFF;
  }
  if (this->status_.mode_raw == 0) {
    return OperatingMode::AUTO;
  }
  return OperatingMode::MANUAL;
}

} // namespace esphome::levoit_humidifier
