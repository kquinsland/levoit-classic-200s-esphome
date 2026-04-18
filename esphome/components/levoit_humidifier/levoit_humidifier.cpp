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
    if (this->rx_buffer_size_ >= RX_BUFFER_CAPACITY) {
      this->increment_decode_failures_("rx ring buffer overflow");
      break;
    }
    const size_t tail = (this->rx_buffer_head_ + this->rx_buffer_size_) %
                        RX_BUFFER_CAPACITY;
    this->rx_buffer_[tail] = byte;
    this->rx_buffer_size_++;
  }
}

void LevoitHumidifier::process_rx_buffer_() {
  DecodedFrame frame;
  size_t frames_processed = 0;
  while (frames_processed < MAX_FRAMES_PER_LOOP && this->try_parse_frame_(frame)) {
    this->handle_frame_(frame);
    frames_processed++;
  }
}

bool LevoitHumidifier::try_parse_frame_(DecodedFrame &frame) {
  while (this->rx_buffer_size_ > 0 && this->rx_buffer_at_(0) != SYNC_BYTE) {
    this->rx_buffer_pop_front_(1);
    this->increment_decode_failures_("discarded byte before sync");
  }

  if (this->rx_buffer_size_ < HEADER_LENGTH) {
    return false;
  }

  const auto payload_length =
      static_cast<size_t>(this->rx_buffer_at_(3) | (this->rx_buffer_at_(4) << 8));
  if (payload_length > MAX_PAYLOAD_LENGTH) {
    this->rx_buffer_pop_front_(1);
    this->increment_decode_failures_("payload too large");
    return this->rx_buffer_size_ > 0;
  }

  const auto frame_length = HEADER_LENGTH + payload_length;
  if (this->rx_buffer_size_ < frame_length) {
    return false;
  }

  frame.flags = this->rx_buffer_at_(1);
  frame.sequence = this->rx_buffer_at_(2);
  const auto checksum = this->rx_buffer_at_(5);
  const auto expected =
      this->compute_rx_checksum_(frame.flags, frame.sequence, payload_length);
  if ((frame.flags & 0x0F) != FLAG_KIND) {
    this->rx_buffer_pop_front_(frame_length);
    this->increment_decode_failures_("unexpected frame kind");
    return this->rx_buffer_size_ > 0;
  }
  if (checksum != expected) {
    this->rx_buffer_pop_front_(frame_length);
    this->increment_decode_failures_("checksum mismatch");
    return this->rx_buffer_size_ > 0;
  }

  if (payload_length > MAX_DECODED_APP_PAYLOAD_LENGTH) {
    this->rx_buffer_pop_front_(frame_length);
    this->increment_decode_failures_("payload too large for decoder");
    return this->rx_buffer_size_ > 0;
  }

  frame.payload_length = payload_length;
  for (size_t i = 0; i < payload_length; i++) {
    frame.payload[i] = this->rx_buffer_at_(HEADER_LENGTH + i);
  }

  this->rx_buffer_pop_front_(frame_length);
  return true;
}

bool LevoitHumidifier::parse_app_payload_(const DecodedFrame &frame,
                                          uint16_t &opcode, uint8_t &status,
                                          const uint8_t *&body,
                                          size_t &body_length) const {
  if (frame.payload_length < 4) {
    return false;
  }

  opcode = static_cast<uint16_t>(frame.payload[1] | (frame.payload[2] << 8));
  status = frame.payload[3];
  body = frame.payload.data() + 4;
  body_length = frame.payload_length - 4;
  return true;
}

void LevoitHumidifier::handle_frame_(const DecodedFrame &frame) {
  uint16_t opcode = 0;
  uint8_t app_status = 0;
  const uint8_t *body = nullptr;
  size_t body_length = 0;
  const bool app_valid =
      this->parse_app_payload_(frame, opcode, app_status, body, body_length);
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

      if (opcode == OPCODE_QUERY_STATUS && body_length >= STATUS_LENGTH) {
        this->handle_status_body_(body, body_length);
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

  if (opcode == OPCODE_STATUS_UPDATE && body_length >= STATUS_LENGTH) {
    this->handle_status_body_(body, body_length);
    return;
  }

  if (opcode == 0xD102 || opcode == 0xD103) {
    if (body_length == 0) {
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
           static_cast<unsigned>(body_length));
}

void LevoitHumidifier::handle_status_body_(const uint8_t *body,
                                           size_t body_length) {
  if (body == nullptr || body_length < STATUS_LENGTH) {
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
  const auto mode = this->current_mode_();
  uint8_t mode_index = 0;
  if (mode == OperatingMode::MANUAL) {
    mode_index = 1;
  } else if (mode == OperatingMode::AUTO) {
    mode_index = 2;
  }

  if (this->mcu_firmware_version_text_sensor_ != nullptr &&
      (!this->published_state_.valid ||
       this->published_state_.version_major != this->status_.version_major ||
       this->published_state_.version_minor != this->status_.version_minor ||
       this->published_state_.version_patch != this->status_.version_patch)) {
    this->format_mcu_firmware_version_();
    this->mcu_firmware_version_text_sensor_->publish_state(
        this->mcu_firmware_version_buffer_);
  }
  if (this->current_humidity_sensor_ != nullptr &&
      (!this->published_state_.valid ||
       this->published_state_.current_humidity !=
           this->status_.current_humidity)) {
    this->current_humidity_sensor_->publish_state(
        this->status_.current_humidity);
  }
  if (this->temperature_sensor_ != nullptr &&
      (!this->published_state_.valid ||
       this->published_state_.current_temperature !=
           this->status_.current_temperature)) {
    this->temperature_sensor_->publish_state(this->status_.current_temperature);
  }
  if (this->water_lacking_binary_sensor_ != nullptr &&
      this->have_water_lacking_state_ &&
      (!this->published_state_.valid ||
       !this->published_state_.have_water_lacking_state ||
       this->published_state_.water_lacking != this->status_.water_lacking)) {
    this->water_lacking_binary_sensor_->publish_state(
        this->status_.water_lacking);
  }

  this->publish_control_states_(mode, false);
  this->published_state_.valid = true;
  this->published_state_.version_major = this->status_.version_major;
  this->published_state_.version_minor = this->status_.version_minor;
  this->published_state_.version_patch = this->status_.version_patch;
  this->published_state_.current_humidity = this->status_.current_humidity;
  this->published_state_.current_temperature = this->status_.current_temperature;
  this->published_state_.have_water_lacking_state = this->have_water_lacking_state_;
  this->published_state_.water_lacking = this->status_.water_lacking;
  this->published_state_.power_enabled = mode != OperatingMode::OFF;
  this->published_state_.display_enabled = this->status_.display_enabled;
  this->published_state_.auto_stop = this->desired_auto_stop_;
  this->published_state_.mode_index = mode_index;
  this->published_state_.target_humidity = this->desired_target_humidity_;
  this->published_state_.manual_intensity = this->desired_manual_intensity_;
}

void LevoitHumidifier::format_mcu_firmware_version_() {
  snprintf(this->mcu_firmware_version_buffer_,
           sizeof(this->mcu_firmware_version_buffer_), "%u.%u.%02u",
           static_cast<unsigned>(this->status_.version_major),
           static_cast<unsigned>(this->status_.version_minor),
           static_cast<unsigned>(this->status_.version_patch));
}

void LevoitHumidifier::publish_control_states_(OperatingMode mode,
                                               bool optimistic) {
  (void)optimistic;
  const bool power_enabled = mode != OperatingMode::OFF;
  if (this->power_switch_ != nullptr &&
      (!this->published_state_.valid ||
       this->published_state_.power_enabled != power_enabled)) {
    this->power_switch_->publish_state(mode != OperatingMode::OFF);
  }
  if (this->display_switch_ != nullptr &&
      (!this->published_state_.valid ||
       this->published_state_.display_enabled != this->status_.display_enabled)) {
    this->display_switch_->publish_state(this->status_.display_enabled);
  }
  if (this->auto_stop_switch_ != nullptr &&
      (!this->published_state_.valid ||
       this->published_state_.auto_stop != this->desired_auto_stop_)) {
    this->auto_stop_switch_->publish_state(this->desired_auto_stop_);
  }
  uint8_t index = 0;
  if (mode == OperatingMode::MANUAL) {
    index = 1;
  } else if (mode == OperatingMode::AUTO) {
    index = 2;
  }
  if (this->mode_select_ != nullptr &&
      (!this->published_state_.valid ||
       this->published_state_.mode_index != index)) {
    this->mode_select_->publish_state(index);
  }
  if (this->target_humidity_number_ != nullptr &&
      (!this->published_state_.valid ||
       this->published_state_.target_humidity !=
           this->desired_target_humidity_)) {
    this->target_humidity_number_->publish_state(
        this->desired_target_humidity_);
  }
  if (this->manual_intensity_number_ != nullptr &&
      (!this->published_state_.valid ||
       this->published_state_.manual_intensity !=
           this->desired_manual_intensity_)) {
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
  std::array<uint8_t, MAX_APP_PAYLOAD_LENGTH> payload{};
  std::array<uint8_t, MAX_FRAME_LENGTH> raw{};
  const size_t payload_length =
      this->build_app_payload_(opcode, nullptr, 0, payload.data(), payload.size());
  const size_t frame_length =
      this->build_frame_(FLAG_KIND | FLAG_ACK, frame.sequence, payload.data(),
                         payload_length, raw.data(), raw.size());
  this->write_array(raw.data(), frame_length);
}

void LevoitHumidifier::queue_status_query_() {
  if (this->has_pending_or_queued_query_()) {
    return;
  }
  this->queue_command_(OPCODE_QUERY_STATUS, {});
}

void LevoitHumidifier::queue_command_(uint16_t opcode,
                                      std::initializer_list<uint8_t> body,
                                      bool ack_requested) {
  if (body.size() > MAX_COMMAND_BODY_LENGTH) {
    ESP_LOGW(TAG, "Cannot queue opcode 0x%04X with %u-byte body; max is %u",
             opcode, static_cast<unsigned>(body.size()),
             static_cast<unsigned>(MAX_COMMAND_BODY_LENGTH));
    return;
  }
  if (this->command_queue_size_ >= COMMAND_QUEUE_CAPACITY) {
    ESP_LOGW(TAG, "Cannot queue opcode 0x%04X; command queue is full", opcode);
    return;
  }

  auto &command =
      this->command_queue_[this->command_queue_index_(this->command_queue_size_)];
  command.opcode = opcode;
  command.ack_requested = ack_requested;
  command.body_length = static_cast<uint8_t>(body.size());
  std::fill(command.body.begin(), command.body.end(), 0);
  std::copy(body.begin(), body.end(), command.body.begin());
  this->command_queue_size_++;
  this->maybe_send_next_command_();
}

void LevoitHumidifier::maybe_send_next_command_() {
  if (this->has_pending_ || this->command_queue_size_ == 0) {
    return;
  }

  auto command = this->command_queue_[this->command_queue_head_];
  this->command_queue_head_ =
      (this->command_queue_head_ + 1) % COMMAND_QUEUE_CAPACITY;
  this->command_queue_size_--;
  this->pending_.sequence = this->next_sequence_++;
  this->pending_.opcode = command.opcode;
  this->pending_.ack_requested = command.ack_requested;
  this->pending_.attempts = 0;
  this->pending_.last_send_ms = 0;
  this->pending_.payload_length = static_cast<uint8_t>(this->build_app_payload_(
      command.opcode, command.body.data(), command.body_length,
      this->pending_.payload.data(), this->pending_.payload.size()));
  this->has_pending_ = true;
  this->transmit_pending_(false);
}

void LevoitHumidifier::transmit_pending_(bool retry) {
  if (!this->has_pending_) {
    return;
  }

  const uint8_t flags =
      FLAG_KIND | (this->pending_.ack_requested ? FLAG_ACK_REQUESTED : 0);
  std::array<uint8_t, MAX_FRAME_LENGTH> raw{};
  const size_t frame_length =
      this->build_frame_(flags, this->pending_.sequence,
                         this->pending_.payload.data(),
                         this->pending_.payload_length, raw.data(), raw.size());
  this->write_array(raw.data(), frame_length);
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

  for (size_t i = 0; i < this->command_queue_size_; i++) {
    if (this->command_queue_[this->command_queue_index_(i)].opcode ==
        OPCODE_QUERY_STATUS) {
      return true;
    }
  }
  return false;
}

size_t LevoitHumidifier::build_app_payload_(uint16_t opcode, const uint8_t *body,
                                            size_t body_length,
                                            uint8_t *payload,
                                            size_t payload_capacity) const {
  const size_t payload_length = 4 + body_length;
  if (payload_length > payload_capacity) {
    return 0;
  }
  payload[0] = 0x01;
  payload[1] = static_cast<uint8_t>(opcode & 0xFF);
  payload[2] = static_cast<uint8_t>((opcode >> 8) & 0xFF);
  payload[3] = 0x00;
  if (body_length > 0 && body != nullptr) {
    std::copy(body, body + body_length, payload + 4);
  }
  return payload_length;
}

size_t LevoitHumidifier::build_frame_(uint8_t flags, uint8_t sequence,
                                      const uint8_t *payload,
                                      size_t payload_length, uint8_t *frame,
                                      size_t frame_capacity) const {
  const size_t frame_length = HEADER_LENGTH + payload_length;
  if (frame_length > frame_capacity) {
    return 0;
  }
  frame[0] = SYNC_BYTE;
  frame[1] = flags;
  frame[2] = sequence;
  frame[3] = static_cast<uint8_t>(payload_length & 0xFF);
  frame[4] = static_cast<uint8_t>((payload_length >> 8) & 0xFF);
  frame[5] =
      this->compute_checksum_(flags, sequence, payload, payload_length);
  if (payload_length > 0 && payload != nullptr) {
    std::copy(payload, payload + payload_length, frame + HEADER_LENGTH);
  }
  return frame_length;
}

uint8_t
LevoitHumidifier::compute_checksum_(uint8_t flags, uint8_t sequence,
                                    const uint8_t *payload,
                                    size_t payload_length) const {
  uint32_t total = SYNC_BYTE + flags + sequence + (payload_length & 0xFF) +
                   ((payload_length >> 8) & 0xFF);
  for (size_t i = 0; i < payload_length; i++) {
    total += payload[i];
  }
  return static_cast<uint8_t>((0xFF - (total & 0xFF)) & 0xFF);
}

uint8_t LevoitHumidifier::compute_rx_checksum_(uint8_t flags, uint8_t sequence,
                                               size_t payload_length) const {
  uint32_t total = SYNC_BYTE + flags + sequence + (payload_length & 0xFF) +
                   ((payload_length >> 8) & 0xFF);
  for (size_t i = 0; i < payload_length; i++) {
    total += this->rx_buffer_at_(HEADER_LENGTH + i);
  }
  return static_cast<uint8_t>((0xFF - (total & 0xFF)) & 0xFF);
}

uint8_t LevoitHumidifier::rx_buffer_at_(size_t offset) const {
  return this->rx_buffer_[(this->rx_buffer_head_ + offset) % RX_BUFFER_CAPACITY];
}

void LevoitHumidifier::rx_buffer_pop_front_(size_t count) {
  count = std::min(count, this->rx_buffer_size_);
  this->rx_buffer_head_ = (this->rx_buffer_head_ + count) % RX_BUFFER_CAPACITY;
  this->rx_buffer_size_ -= count;
}

size_t LevoitHumidifier::command_queue_index_(size_t offset) const {
  return (this->command_queue_head_ + offset) % COMMAND_QUEUE_CAPACITY;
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
