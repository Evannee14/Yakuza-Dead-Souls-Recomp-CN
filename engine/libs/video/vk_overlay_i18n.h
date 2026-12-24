/*
 * vk_overlay_i18n -- the overlay's text in the player's language (F2 menu, HUD,
 * notices, the save list and the message dialog).
 *
 * The code keeps writing its text in English; vk_ov_tr turns it into the
 * language of PS3_UI_LANG ("zh" = Simplified Chinese, set by the launcher;
 * anything else = English) at the moment it is drawn, from the table in
 * vk_overlay_i18n_zh.inc. A key may hold "{}" holes, so it also matches text
 * built with printf; what filled a hole is translated in turn. Text the table
 * lacks (a mod's name, a path, the game's own sentences) is drawn as it is.
 * stderr lines, row ids and settings stay in English (tests wait on them).
 *
 * Render thread only (the ImGui frame). A returned pointer lives until the next
 * vk_ov_tr_frame.
 */
#ifndef VK_OVERLAY_I18N_H
#define VK_OVERLAY_I18N_H

#include <string>
struct ImFont;

bool        vk_ov_zh(void);
void        vk_ov_tr_frame(void);                    /* once a frame, before anything is drawn */
const char* vk_ov_tr(const char* s);                 /* "text##id" keeps its id */
const char* vk_ov_trf(const char* fmt, ...);         /* printf, then vk_ov_tr */
bool        vk_ov_cjk(const char* s);                /* has a Chinese / Japanese / Korean character */
/* `s` with line breaks so it fits in w pixels: Chinese and Japanese have no spaces to break at
 * (ImGui breaks at spaces only). Text without such characters comes back as it is. */
std::string vk_ov_wrap(ImFont* f, float size, const char* s, float w);
/* after a face is added at `px`: the characters it lacks, from the PC's own CJK font */
void        vk_ov_add_cjk(float px, bool bold);

#endif
