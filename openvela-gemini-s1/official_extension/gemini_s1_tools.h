#pragma once

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

int gemini_environment_read_execute(const char *input_json, char *output,
                                    size_t output_size);
int gemini_device_status_execute(const char *input_json, char *output,
                                 size_t output_size);
int gemini_home_state_set_execute(const char *input_json, char *output,
                                  size_t output_size);
int gemini_capability_emit_execute(const char *input_json, char *output,
                                   size_t output_size);
int gemini_qq_notify_execute(const char *input_json, char *output,
                             size_t output_size);
int gemini_audio_speak_execute(const char *input_json, char *output,
                               size_t output_size);
void gemini_register_smart_home_tools(void);

#ifdef __cplusplus
}
#endif
