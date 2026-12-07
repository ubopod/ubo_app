/* Unit test: StatusBarData translation must never report non-zero counts with
 * NULL array pointers when malloc fails (e.g. under ESP32 memory pressure).
 */

#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include <pb_encode.h>

#include "ubo_client.pb.h"
#include "ubo_lvgl.h"

/* Stub LVGL renderer hooks required by view_translate.c. */
static bool g_set_status_bar_called = false;
static bool g_null_with_nonzero_count = false;
static int g_last_icon_count = -1;
static int g_last_header_icon_count = -1;
static int g_last_progress_count = -1;

void ubo_lvgl_render_home(const ubo_home_view *v) { (void)v; }
void ubo_lvgl_render_menu(const ubo_menu_view *v) { (void)v; }
void ubo_lvgl_render_notification(const ubo_notification_view *v) { (void)v; }
void ubo_lvgl_render_prompt(const ubo_prompt_view *v) { (void)v; }
void ubo_lvgl_render_instruction(const ubo_instruction_view *v) { (void)v; }
void ubo_lvgl_render_application(const ubo_application_view *v) { (void)v; }
void ubo_lvgl_render_chat(const ubo_chat_view *v) { (void)v; }
void ubo_lvgl_render_render(const ubo_render_view *v) { (void)v; }

void ubo_lvgl_set_status_bar(const ubo_status_bar *s) {
    g_set_status_bar_called = true;
    g_last_icon_count = s->icon_count;
    g_last_header_icon_count = s->header_icon_count;
    g_last_progress_count = s->progress_count;
    if ((s->icons == NULL && s->icon_count > 0) ||
        (s->header_icons == NULL && s->header_icon_count > 0) ||
        (s->progress_notifications == NULL && s->progress_count > 0)) {
        g_null_with_nonzero_count = true;
    }
}

/* Intercept malloc inside view_translate.c to simulate OOM on array allocs. */
static bool g_fail_malloc = false;
static void *test_malloc(size_t sz) {
    if (g_fail_malloc) {
        return NULL;
    }
    return malloc(sz);
}

#define malloc test_malloc
#include "../view_translate.c"
#undef malloc

int main(void) {
    /* Build a StatusBarData with 1 icon, 1 header_icon, and 1 progress item. */
    ubo_client_StatusIconData icon = ubo_client_StatusIconData_init_zero;
    icon.symbol = "A";
    icon.color = "#ffffff";
    ubo_client_StatusBarData_Icons icons =
        ubo_client_StatusBarData_Icons_init_zero;
    icons.items = &icon;
    icons.items_count = 1;

    ubo_client_StatusIconData hicon = ubo_client_StatusIconData_init_zero;
    hicon.symbol = "B";
    hicon.color = "#ffffff";
    ubo_client_StatusBarData_HeaderIcons hicons =
        ubo_client_StatusBarData_HeaderIcons_init_zero;
    hicons.items = &hicon;
    hicons.items_count = 1;

    float progress_val = 0.5f;
    ubo_client_ProgressNotificationData pitem =
        ubo_client_ProgressNotificationData_init_zero;
    pitem.id = "p1";
    pitem.progress = &progress_val;
    pitem.color = "#00ff00";
    ubo_client_StatusBarData_ProgressNotifications plist =
        ubo_client_StatusBarData_ProgressNotifications_init_zero;
    plist.items = &pitem;
    plist.items_count = 1;

    ubo_client_StatusBarData sb = ubo_client_StatusBarData_init_zero;
    sb.icons = &icons;
    sb.header_icons = &hicons;
    sb.progress_notifications = &plist;

    uint8_t buf[512];
    pb_ostream_t os = pb_ostream_from_buffer(buf, sizeof(buf));
    assert(pb_encode(&os, ubo_client_StatusBarData_fields, &sb));

    /* Force malloc inside view_translate.c to fail while pb_decode still uses
     * real malloc (compiled in its own translation unit). */
    g_fail_malloc = true;
    ubo_view_render_status_bar(buf, os.bytes_written);
    g_fail_malloc = false;

    assert(g_set_status_bar_called);
    assert(!g_null_with_nonzero_count);
    assert(g_last_icon_count == 0);
    assert(g_last_header_icon_count == 0);
    assert(g_last_progress_count == 0);

    printf("test_view_translate_oom: OK\n");
    return 0;
}
