/*
 * PS3_TEXT_PATCH: a fan translation's in-program text, written over the loaded executable and
 * minigame modules (tools/text_patch.py makes and documents the file).
 *
 * A translation that changes only data in EBOOT.BIN and the .sprx modules runs on the original
 * lift; its encrypted executables cannot be unwrapped at install time, so it arrives as byte
 * replacements instead. Each entry carries the original bytes: it is written only where they
 * are found (or already replaced), so a patch never lands on code it was not made for.
 */
#ifndef PS3RECOMP_TEXT_PATCH_H
#define PS3RECOMP_TEXT_PATCH_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Apply the section `section` of $PS3_TEXT_PATCH at guest address `base` + each entry's address.
 * "EBOOT" (base 0) after the executable is loaded; a module's file name, without what follows
 * its first '.', at its load base after its image is placed. No variable, no file or no such
 * section: nothing happens. Returns the number of entries written. */
int ps3_text_patch_apply(const char* section, uint32_t base);

/* The section name of a module file ("/dev_bdvd/.../mng_shogi_ps3_release_masspro.ppu.sprx" ->
 * "mng_shogi_ps3_release_masspro") applied at `base`. */
int ps3_text_patch_apply_module(const char* file, uint32_t base);

#ifdef __cplusplus
}
#endif

#endif /* PS3RECOMP_TEXT_PATCH_H */
