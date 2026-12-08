/*
 * Gemini-S1 smart-home tools for OpenVela AI Agent.
 *
 * These tools follow the official packages_ai_agent registry style. They keep
 * device-specific sensor access behind generic smart-home capabilities so the
 * Agent can reason over "environment.read" and "device.status" instead of
 * product-specific branches.
 */

#include "gemini_s1_tools.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdbool.h>
#include <sys/stat.h>
#include <string.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

#include <sensor/humi.h>
#include <sensor/light.h>
#include <sensor/prox.h>
#include <sensor/temp.h>
#include <uORB/uORB.h>

#include "cJSON.h"
#include "infra/vela_tls.h"
#include "tools/tool_registry.h"
#include "voice/voice_channel.h"

#ifndef OK
#define OK 0
#endif

#ifndef ERROR
#define ERROR (-1)
#endif

#define GEMINI_SENSOR_TIMEOUT_MS 1200
#define GEMINI_AGENT_DATA_DIR "/data/ai_agent"
#define GEMINI_RUNTIME_DATA_DIR "/data/agent"
#define GEMINI_HOME_STATE_LOG GEMINI_AGENT_DATA_DIR "/home_state.jsonl"
#define GEMINI_CAPABILITY_OUTBOX GEMINI_AGENT_DATA_DIR "/capability_outbox.jsonl"
#define GEMINI_QQ_CONFIG GEMINI_AGENT_DATA_DIR "/config/qqbot.json"
#define GEMINI_QQ_CONFIG_LEGACY GEMINI_RUNTIME_DATA_DIR "/qqbot.json"
#define GEMINI_QQ_RESP_BUF_SIZE 8192

static char g_qq_access_token[256];
static long long g_qq_token_expires_at_ms;

static int read_sensor_node(const char *path, void *data, size_t data_size)
{
    int fd = open(path, O_RDONLY | O_NONBLOCK);
    ssize_t nread;

    if (fd < 0) {
        return ERROR;
    }

    nread = read(fd, data, data_size);
    close(fd);

    return nread == (ssize_t)data_size ? OK : ERROR;
}

static int wait_topic(int fd, int timeout_ms)
{
    struct pollfd pfd;

    if (fd < 0) {
        return ERROR;
    }

    pfd.fd = fd;
    pfd.events = POLLIN;
    pfd.revents = 0;

    if (poll(&pfd, 1, timeout_ms) <= 0) {
        return ERROR;
    }

    return (pfd.revents & POLLIN) ? OK : ERROR;
}

static int read_temp(float *value)
{
    int fd = orb_subscribe_multi(ORB_ID(sensor_temp), 0);
    struct sensor_temp data;
    int ret;

    if (fd >= 0) {
        wait_topic(fd, GEMINI_SENSOR_TIMEOUT_MS);
        ret = orb_copy(ORB_ID(sensor_temp), fd, &data);
        orb_unsubscribe(fd);
        if (ret == OK) {
            *value = data.temperature;
            return OK;
        }
    }

    if (read_sensor_node("/dev/sensor/temp0", &data, sizeof(data)) == OK) {
        *value = data.temperature;
        return OK;
    }

    return ERROR;
}

static int read_humi(float *value)
{
    int fd = orb_subscribe_multi(ORB_ID(sensor_humi), 0);
    struct sensor_humi data;
    int ret;

    if (fd >= 0) {
        wait_topic(fd, GEMINI_SENSOR_TIMEOUT_MS);
        ret = orb_copy(ORB_ID(sensor_humi), fd, &data);
        orb_unsubscribe(fd);
        if (ret == OK) {
            *value = data.humidity;
            return OK;
        }
    }

    if (read_sensor_node("/dev/sensor/humi0", &data, sizeof(data)) == OK) {
        *value = data.humidity;
        return OK;
    }

    return ERROR;
}

static int read_light(float *lux)
{
    int fd = orb_subscribe_multi(ORB_ID(sensor_light), 0);
    struct sensor_light data;
    int ret;

    if (fd >= 0) {
        wait_topic(fd, GEMINI_SENSOR_TIMEOUT_MS);
        ret = orb_copy(ORB_ID(sensor_light), fd, &data);
        orb_unsubscribe(fd);
        if (ret == OK) {
            *lux = data.light;
            return OK;
        }
    }

    if (read_sensor_node("/dev/sensor/light0", &data, sizeof(data)) == OK) {
        *lux = data.light;
        return OK;
    }

    return ERROR;
}

static int read_prox(float *distance_cm)
{
    int fd = orb_subscribe_multi(ORB_ID(sensor_prox), 0);
    struct sensor_prox data;
    int ret;

    if (fd >= 0) {
        wait_topic(fd, GEMINI_SENSOR_TIMEOUT_MS);
        ret = orb_copy(ORB_ID(sensor_prox), fd, &data);
        orb_unsubscribe(fd);
        if (ret == OK) {
            *distance_cm = data.proximity;
            return OK;
        }
    }

    if (read_sensor_node("/dev/sensor/prox0", &data, sizeof(data)) == OK) {
        *distance_cm = data.proximity;
        return OK;
    }

    return ERROR;
}

int gemini_environment_read_execute(const char *input_json, char *output,
                                    size_t output_size)
{
    (void)input_json;

    float temp = 0.0f;
    float humi = 0.0f;
    float light = 0.0f;
    float prox = 0.0f;

    int ok_temp = read_temp(&temp);
    int ok_humi = read_humi(&humi);
    int ok_light = read_light(&light);
    int ok_prox = read_prox(&prox);

    snprintf(output, output_size,
             "{"
             "\"type\":\"environment\","
             "\"temperature_c\":{\"ok\":%s,\"value\":%.2f},"
             "\"humidity_percent\":{\"ok\":%s,\"value\":%.2f},"
             "\"light_lux\":{\"ok\":%s,\"value\":%.2f},"
             "\"proximity_cm\":{\"ok\":%s,\"value\":%.2f}"
             "}",
             ok_temp == OK ? "true" : "false", temp,
             ok_humi == OK ? "true" : "false", humi,
             ok_light == OK ? "true" : "false", light,
             ok_prox == OK ? "true" : "false", prox);

    return (ok_temp == OK || ok_humi == OK || ok_light == OK || ok_prox == OK)
               ? OK
               : ERROR;
}

static void read_proc_like(const char *path, char *buf, size_t buf_size)
{
    FILE *fp = fopen(path, "r");
    if (!fp) {
        snprintf(buf, buf_size, "unavailable(errno=%d)", errno);
        return;
    }

    size_t n = fread(buf, 1, buf_size - 1, fp);
    buf[n] = '\0';
    fclose(fp);
}

int gemini_device_status_execute(const char *input_json, char *output,
                                 size_t output_size)
{
    (void)input_json;

    char uptime[96];
    char meminfo[384];

    read_proc_like("/proc/uptime", uptime, sizeof(uptime));
    read_proc_like("/proc/meminfo", meminfo, sizeof(meminfo));

    size_t n = strlen(uptime);
    while (n > 0 && (uptime[n - 1] == '\n' || uptime[n - 1] == '\r')) {
        uptime[--n] = '\0';
    }

    for (char *p = meminfo; *p; p++) {
        if (*p == '\n' || *p == '\r') {
            *p = ';';
        }
        if (*p == '"') {
            *p = '\'';
        }
    }

    snprintf(output, output_size,
             "{"
             "\"type\":\"device_status\","
             "\"platform\":\"Gemini-S1/OpenVela\","
             "\"uptime\":\"%s\","
             "\"meminfo\":\"%s\""
             "}",
             uptime, meminfo);

    return OK;
}

static const char *safe_json_object(const char *input_json)
{
    if (!input_json || input_json[0] == '\0') {
        return "{}";
    }

    while (*input_json == ' ' || *input_json == '\t' || *input_json == '\n' ||
           *input_json == '\r') {
        input_json++;
    }

    return input_json[0] == '{' ? input_json : "{}";
}

static long long unix_ms(void)
{
    struct timespec ts;

    if (clock_gettime(CLOCK_REALTIME, &ts) != 0) {
        return 0;
    }

    return ((long long)ts.tv_sec * 1000LL) + (ts.tv_nsec / 1000000LL);
}

static int append_agent_jsonl(const char *path, const char *record_type,
                              const char *payload)
{
    FILE *fp;

    if (!path || !record_type) {
        return ERROR;
    }

    mkdir(GEMINI_AGENT_DATA_DIR, 0777);

    fp = fopen(path, "a");
    if (!fp) {
        return ERROR;
    }

    fprintf(fp,
            "{\"ts_ms\":%lld,\"source\":\"openvela:gemini_s1\","
            "\"record_type\":\"%s\",\"payload\":%s}\n",
            unix_ms(), record_type, safe_json_object(payload));
    fclose(fp);

    return OK;
}

static char *read_text_file_alloc(const char *path, size_t max_bytes)
{
    FILE *fp = fopen(path, "r");
    long size;
    char *buf;
    size_t n;

    if (!fp) {
        return NULL;
    }

    if (fseek(fp, 0, SEEK_END) != 0) {
        fclose(fp);
        return NULL;
    }
    size = ftell(fp);
    if (size < 0 || (size_t)size > max_bytes) {
        fclose(fp);
        return NULL;
    }
    rewind(fp);

    buf = (char *)calloc(1, (size_t)size + 1);
    if (!buf) {
        fclose(fp);
        return NULL;
    }

    n = fread(buf, 1, (size_t)size, fp);
    buf[n] = '\0';
    fclose(fp);
    return buf;
}

static const char *json_get_string(cJSON *root, const char *key,
                                   const char *fallback)
{
    cJSON *item = cJSON_GetObjectItem(root, key);
    return cJSON_IsString(item) && item->valuestring ? item->valuestring
                                                     : fallback;
}

static int load_qq_config(char *app_id, size_t app_id_size,
                          char *client_secret, size_t secret_size,
                          char *user_openid, size_t user_size,
                          char *group_openid, size_t group_size,
                          char *target, size_t target_size)
{
    char *raw = read_text_file_alloc(GEMINI_QQ_CONFIG, 4096);
    cJSON *root;
    const char *value;

    if (!raw) {
        raw = read_text_file_alloc(GEMINI_QQ_CONFIG_LEGACY, 4096);
        if (!raw) {
            return ERROR;
        }
    }

    root = cJSON_Parse(raw);
    free(raw);
    if (!root) {
        return ERROR;
    }

    value = json_get_string(root, "app_id", "");
    snprintf(app_id, app_id_size, "%s", value);
    value = json_get_string(root, "client_secret", "");
    snprintf(client_secret, secret_size, "%s", value);
    value = json_get_string(root, "notify_user_openid", "");
    snprintf(user_openid, user_size, "%s", value);
    value = json_get_string(root, "notify_group_openid", "");
    snprintf(group_openid, group_size, "%s", value);
    value = json_get_string(root, "notify_target", user_openid[0] ? "c2c" : "group");
    snprintf(target, target_size, "%s", value);

    cJSON_Delete(root);
    return (app_id[0] && client_secret[0] &&
            ((strcmp(target, "group") == 0 && group_openid[0]) ||
             (strcmp(target, "group") != 0 && user_openid[0])))
               ? OK
               : ERROR;
}

static int qq_refresh_token(const char *app_id, const char *client_secret,
                            char *err, size_t err_size)
{
    cJSON *body = cJSON_CreateObject();
    char *body_str;
    char *resp;
    int status;
    cJSON *root;
    cJSON *token_item;
    cJSON *expires_item;
    int expires_in = 7200;

    if (!body) {
        snprintf(err, err_size, "oom_body");
        return ERROR;
    }

    cJSON_AddStringToObject(body, "appId", app_id);
    cJSON_AddStringToObject(body, "clientSecret", client_secret);
    body_str = cJSON_PrintUnformatted(body);
    cJSON_Delete(body);
    if (!body_str) {
        snprintf(err, err_size, "oom_body_str");
        return ERROR;
    }

    resp = (char *)calloc(1, GEMINI_QQ_RESP_BUF_SIZE);
    if (!resp) {
        free(body_str);
        snprintf(err, err_size, "oom_resp");
        return ERROR;
    }

    status = vela_https_post_json("bots.qq.com", "443",
                                  "/app/getAppAccessToken", NULL, body_str,
                                  resp, GEMINI_QQ_RESP_BUF_SIZE);
    free(body_str);
    if (status != 200) {
        snprintf(err, err_size, "token_http_%d:%.160s", status, resp);
        free(resp);
        return ERROR;
    }

    root = cJSON_Parse(resp);
    free(resp);
    if (!root) {
        snprintf(err, err_size, "token_bad_json");
        return ERROR;
    }

    token_item = cJSON_GetObjectItem(root, "access_token");
    expires_item = cJSON_GetObjectItem(root, "expires_in");
    if (!cJSON_IsString(token_item) || !token_item->valuestring) {
        cJSON_Delete(root);
        snprintf(err, err_size, "token_missing");
        return ERROR;
    }
    if (cJSON_IsNumber(expires_item) && expires_item->valueint > 0) {
        expires_in = expires_item->valueint;
    }

    snprintf(g_qq_access_token, sizeof(g_qq_access_token), "%s",
             token_item->valuestring);
    g_qq_token_expires_at_ms = unix_ms() + ((long long)expires_in * 1000LL);
    cJSON_Delete(root);
    return OK;
}

static int qq_ensure_token(const char *app_id, const char *client_secret,
                           char *err, size_t err_size)
{
    long long now = unix_ms();

    if (g_qq_access_token[0] && now > 0 &&
        g_qq_token_expires_at_ms > now + 300000LL) {
        return OK;
    }

    return qq_refresh_token(app_id, client_secret, err, err_size);
}

static int qq_send_text(const char *target, const char *user_openid,
                        const char *group_openid, const char *message,
                        char *provider_resp, size_t provider_resp_size,
                        char *err, size_t err_size)
{
    char auth[320];
    char path[192];
    cJSON *body = cJSON_CreateObject();
    char *body_str;
    int status;
    vela_header_t hdrs[2];

    if (!body) {
        snprintf(err, err_size, "oom_message_body");
        return ERROR;
    }

    cJSON_AddStringToObject(body, "content", message);
    cJSON_AddNumberToObject(body, "msg_type", 0);
    body_str = cJSON_PrintUnformatted(body);
    cJSON_Delete(body);
    if (!body_str) {
        snprintf(err, err_size, "oom_message_json");
        return ERROR;
    }

    if (strcmp(target, "group") == 0) {
        snprintf(path, sizeof(path), "/v2/groups/%s/messages", group_openid);
    } else {
        snprintf(path, sizeof(path), "/v2/users/%s/messages", user_openid);
    }

    snprintf(auth, sizeof(auth), "QQBot %s", g_qq_access_token);
    hdrs[0].name = "Authorization";
    hdrs[0].value = auth;
    hdrs[1].name = NULL;
    hdrs[1].value = NULL;

    status = vela_https_post_json("api.sgroup.qq.com", "443", path, hdrs,
                                  body_str, provider_resp, provider_resp_size);
    free(body_str);

    if (status != 200 && status != 201) {
        snprintf(err, err_size, "message_http_%d:%.160s", status,
                 provider_resp ? provider_resp : "");
        return ERROR;
    }

    return OK;
}

int gemini_qq_notify_execute(const char *input_json, char *output,
                             size_t output_size)
{
    char app_id[64];
    char client_secret[160];
    char user_openid[128];
    char group_openid[128];
    char target[16];
    char err[256] = "";
    char message[1024];
    char provider_resp[1024];
    cJSON *input;
    const char *summary;
    const char *severity;
    int ret;

    if (load_qq_config(app_id, sizeof(app_id), client_secret,
                       sizeof(client_secret), user_openid, sizeof(user_openid),
                       group_openid, sizeof(group_openid), target,
                       sizeof(target)) != OK) {
        snprintf(output, output_size,
                 "{\"type\":\"qq_notify\",\"ok\":false,"
                 "\"error\":\"missing_or_invalid_config\","
                 "\"config_path\":\"%s\"}",
                 GEMINI_QQ_CONFIG);
        return ERROR;
    }

    input = cJSON_Parse(safe_json_object(input_json));
    summary = "Gemini-S1 OpenVela Agent notification";
    severity = "notice";
    if (input) {
        summary = json_get_string(input, "message",
                  json_get_string(input, "summary", summary));
        severity = json_get_string(input, "severity", severity);
    }

    snprintf(message, sizeof(message), "OpenVela管家\n[%s] %s", severity,
             summary);

    if (qq_ensure_token(app_id, client_secret, err, sizeof(err)) != OK) {
        if (input) {
            cJSON_Delete(input);
        }
        snprintf(output, output_size,
                 "{\"type\":\"qq_notify\",\"ok\":false,"
                 "\"stage\":\"access_token\",\"error\":\"%s\"}",
                 err);
        return ERROR;
    }

    memset(provider_resp, 0, sizeof(provider_resp));
    ret = qq_send_text(target, user_openid, group_openid, message,
                       provider_resp, sizeof(provider_resp), err, sizeof(err));

    if (input) {
        cJSON_Delete(input);
    }

    snprintf(output, output_size,
             "{\"type\":\"qq_notify\",\"ok\":%s,"
             "\"target\":\"%s\",\"provider_response\":%.600s%s}",
             ret == OK ? "true" : "false", target,
             provider_resp[0] ? provider_resp : "{}",
             ret == OK ? "" : ",\"error\":\"send_failed\"");

    return ret;
}

int gemini_audio_speak_execute(const char *input_json, char *output,
                               size_t output_size)
{
    cJSON *input = cJSON_Parse(safe_json_object(input_json));
    const char *text = "Gemini-S1 OpenVela Agent audio event";
    const char *endpoint = "audio:any";
    const char *priority = "notice";
    cJSON *event;
    char *event_str = NULL;
    int outbox_ret = ERROR;
    int speak_ret = ERROR;

    if (input) {
        text = json_get_string(input, "text",
               json_get_string(input, "message",
               json_get_string(input, "payload", text)));
        endpoint = json_get_string(input, "endpoint",
                   json_get_string(input, "target", endpoint));
        priority = json_get_string(input, "priority", priority);
    }

    event = cJSON_CreateObject();
    if (event) {
        cJSON_AddStringToObject(event, "target", endpoint);
        cJSON_AddStringToObject(event, "capability", "communication.audio.speak");
        cJSON_AddStringToObject(event, "payload", text);
        cJSON_AddStringToObject(event, "priority", priority);
        cJSON_AddStringToObject(event, "route_policy",
                                "prefer_board_a2dp_source_then_gateway");
        event_str = cJSON_PrintUnformatted(event);
        cJSON_Delete(event);
    }

    if (event_str) {
        outbox_ret = append_agent_jsonl(GEMINI_CAPABILITY_OUTBOX,
                                        "capability_event", event_str);
    }

    speak_ret = voice_channel_speak(text);

    snprintf(output, output_size,
             "{"
             "\"type\":\"audio_speak\","
             "\"ok\":%s,"
             "\"queued\":%s,"
             "\"delivered\":%s,"
             "\"target\":\"%s\","
             "\"capability\":\"communication.audio.speak\","
             "\"route_status\":\"%s\","
             "\"speak_ret\":%d,"
             "\"reason\":\"%s\","
             "\"outbox\":\"%s\""
             "}",
             (speak_ret == OK || outbox_ret == OK) ? "true" : "false",
             outbox_ret == OK ? "true" : "false",
             speak_ret == OK ? "true" : "false", endpoint,
             speak_ret == OK ? "delivered_by_voice_channel" :
             (outbox_ret == OK ? "queued_waiting_for_audio_route" :
              "audio_route_failed"),
             speak_ret,
             speak_ret == OK ? "voice_channel_speak_confirmed" :
             (outbox_ret == OK ?
              "voice_channel_speak_failed_but_audio_event_queued" :
              "voice_channel_speak_failed_and_event_queue_failed"),
             GEMINI_CAPABILITY_OUTBOX);

    if (event_str) {
        free(event_str);
    }
    if (input) {
        cJSON_Delete(input);
    }

    return (speak_ret == OK || outbox_ret == OK) ? OK : ERROR;
}

int gemini_home_state_set_execute(const char *input_json, char *output,
                                  size_t output_size)
{
    int ret = append_agent_jsonl(GEMINI_HOME_STATE_LOG, "home_state",
                                 input_json);

    snprintf(output, output_size,
             "{"
             "\"type\":\"home_state\","
             "\"ok\":%s,"
             "\"path\":\"%s\","
             "\"input\":%s"
             "}",
             ret == OK ? "true" : "false", GEMINI_HOME_STATE_LOG,
             safe_json_object(input_json));

    return ret;
}

int gemini_capability_emit_execute(const char *input_json, char *output,
                                   size_t output_size)
{
    int ret = append_agent_jsonl(GEMINI_CAPABILITY_OUTBOX, "capability_event",
                                 input_json);
    cJSON *input = cJSON_Parse(safe_json_object(input_json));
    const char *target = input ? json_get_string(input, "target", "") : "";
    const char *capability = input ? json_get_string(input, "capability", "") : "";
    const char *payload = input ? json_get_string(input, "payload", "") : "";
    const char *priority = input ? json_get_string(input, "priority", "notice") : "notice";
    bool should_notify_qq =
        ret == OK && strcmp(target, "communication:qq_owner") == 0 &&
        strcmp(capability, "communication.message.send") == 0 && payload[0];

    if (should_notify_qq) {
        cJSON *notify = cJSON_CreateObject();
        char *notify_str = NULL;
        char notify_output[1024];
        int notify_ret = ERROR;

        if (notify) {
            cJSON_AddStringToObject(notify, "summary", payload);
            cJSON_AddStringToObject(notify, "severity", priority);
            notify_str = cJSON_PrintUnformatted(notify);
            cJSON_Delete(notify);
        }

        if (notify_str) {
            memset(notify_output, 0, sizeof(notify_output));
            notify_ret = gemini_qq_notify_execute(notify_str, notify_output,
                                                  sizeof(notify_output));
            free(notify_str);
        } else {
            memset(notify_output, 0, sizeof(notify_output));
        }

        snprintf(output, output_size,
                 "{"
                 "\"type\":\"capability_event\","
                 "\"ok\":%s,"
                 "\"source\":\"openvela:gemini_s1\","
                 "\"outbox\":\"%s\","
                 "\"transport\":\"qq\","
                 "\"transport_ok\":%s,"
                 "\"transport_result\":%.700s,"
                 "\"input\":%s"
                 "}",
                 ret == OK ? "true" : "false", GEMINI_CAPABILITY_OUTBOX,
                 notify_ret == OK ? "true" : "false",
                 notify_output[0] ? notify_output : "{}",
                 safe_json_object(input_json));

        if (input) {
            cJSON_Delete(input);
        }

        return notify_ret;
    }

    snprintf(output, output_size,
             "{"
             "\"type\":\"capability_event\","
             "\"ok\":%s,"
             "\"source\":\"openvela:gemini_s1\","
             "\"outbox\":\"%s\","
             "\"input\":%s"
             "}",
             ret == OK ? "true" : "false", GEMINI_CAPABILITY_OUTBOX,
             safe_json_object(input_json));

    if (input) {
        cJSON_Delete(input);
    }

    return ret;
}

static char *gemini_get_tools_json(void)
{
    const char *json =
        "["
        "{"
        "\"name\":\"gemini_environment_read\","
        "\"description\":\"Read Gemini-S1 local smart-home environment sensors: SHTC3 temperature/humidity and LTR553 light/proximity.\","
        "\"input_schema\":{\"type\":\"object\",\"properties\":{},\"required\":[]}"
        "},"
        "{"
        "\"name\":\"gemini_device_status\","
        "\"description\":\"Read Gemini-S1 local device status such as uptime and memory.\","
        "\"input_schema\":{\"type\":\"object\",\"properties\":{},\"required\":[]}"
        "},"
        "{"
        "\"name\":\"gemini_home_state_set\","
        "\"description\":\"Set a smart-home device or scene state through the Gemini-S1 capability model. The state is persisted as board-side JSONL evidence for later synchronization.\","
        "\"input_schema\":{\"type\":\"object\",\"properties\":{"
        "\"device\":{\"type\":\"string\",\"description\":\"Logical device id, e.g. living_room.light or study.fan\"},"
        "\"capability\":{\"type\":\"string\",\"description\":\"Capability being controlled, e.g. light.power, climate.mode, scene.active\"},"
        "\"state\":{\"type\":\"string\",\"description\":\"Desired state or short JSON-encoded state description\"},"
        "\"reason\":{\"type\":\"string\",\"description\":\"Natural-language reason for the action\"}"
        "},\"required\":[\"device\",\"capability\",\"state\"]}"
        "},"
        "{"
        "\"name\":\"gemini_capability_emit\","
        "\"description\":\"Emit a generic UAgentOS/OpenClaw-style capability event from Gemini-S1 to the device fabric outbox. Use this for QQ, speaker, camera, printer, or future endpoints without hardcoding product-specific branches.\","
        "\"input_schema\":{\"type\":\"object\",\"properties\":{"
        "\"target\":{\"type\":\"string\",\"description\":\"Endpoint id or selector, e.g. audio:xiaomi_speaker or communication:qq_owner\"},"
        "\"capability\":{\"type\":\"string\",\"description\":\"Capability name, e.g. communication.audio.speak, communication.message.send, output.print.image\"},"
        "\"payload\":{\"type\":\"string\",\"description\":\"Human-readable payload or compact JSON string for the endpoint\"},"
        "\"priority\":{\"type\":\"string\",\"description\":\"notice, warning, urgent, or background\"}"
        "},\"required\":[\"target\",\"capability\",\"payload\"]}"
        "},"
        "{"
        "\"name\":\"gemini_qq_notify\","
        "\"description\":\"Send a human-facing notification directly from the Gemini-S1 OpenVela Agent through a QQ Bot endpoint. Credentials live in /data/ai_agent/config/qqbot.json, with /data/agent/qqbot.json kept as a legacy fallback, so the endpoint can be changed without rebuilding firmware.\","
        "\"input_schema\":{\"type\":\"object\",\"properties\":{"
        "\"summary\":{\"type\":\"string\",\"description\":\"Natural-language event summary to send.\"},"
        "\"message\":{\"type\":\"string\",\"description\":\"Optional notification text; overrides summary.\"},"
        "\"severity\":{\"type\":\"string\",\"description\":\"notice, warning, urgent, or background\"}"
        "},\"required\":[\"summary\"]}"
        "},"
        "{"
        "\"name\":\"gemini_audio_speak\","
        "\"description\":\"Request a user-facing audio utterance through the device-fabric audio endpoint. The tool queues a communication.audio.speak event on board; the returned delivered field tells whether a concrete speaker route has already confirmed playback.\","
        "\"input_schema\":{\"type\":\"object\",\"properties\":{"
        "\"text\":{\"type\":\"string\",\"description\":\"Natural-language text to speak.\"},"
        "\"endpoint\":{\"type\":\"string\",\"description\":\"Audio endpoint selector, e.g. audio:xiaomi_speaker or audio:any\"},"
        "\"priority\":{\"type\":\"string\",\"description\":\"notice, warning, urgent, or background\"}"
        "},\"required\":[\"text\"]}"
        "}"
        "]";

    char *copy = (char *)malloc(strlen(json) + 1);
    if (!copy) {
        return NULL;
    }
    strcpy(copy, json);
    return copy;
}

static int gemini_execute_tool(const char *name, const char *input_json,
                               char *output, size_t output_size)
{
    if (!name) {
        return ERROR;
    }

    if (strcmp(name, "gemini_environment_read") == 0) {
        return gemini_environment_read_execute(input_json, output, output_size);
    }

    if (strcmp(name, "gemini_device_status") == 0) {
        return gemini_device_status_execute(input_json, output, output_size);
    }

    if (strcmp(name, "gemini_home_state_set") == 0) {
        return gemini_home_state_set_execute(input_json, output, output_size);
    }

    if (strcmp(name, "gemini_capability_emit") == 0) {
        return gemini_capability_emit_execute(input_json, output, output_size);
    }

    if (strcmp(name, "gemini_qq_notify") == 0) {
        return gemini_qq_notify_execute(input_json, output, output_size);
    }

    if (strcmp(name, "gemini_audio_speak") == 0) {
        return gemini_audio_speak_execute(input_json, output, output_size);
    }

    return ERROR;
}

void gemini_register_smart_home_tools(void)
{
    tool_registry_register_provider("gemini_s1", gemini_get_tools_json,
                                    gemini_execute_tool);
}
