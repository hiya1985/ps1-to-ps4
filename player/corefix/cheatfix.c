/* Make code-patching cheats work with the Lightrec JIT.
 *
 * PCSX ReARMed's ApplyCheats() writes cheat values straight into PS1 RAM. That is fine for
 * values like money or HP, but some cheats patch the game's MIPS program code instead
 * (e.g. Alundra "Walk Thru Walls" replaces two instructions). The JIT has already
 * translated that code and keeps running its old translation, because nothing tells it the
 * code changed - so those cheats silently do nothing.
 *
 * The player links with --wrap=ApplyCheats: this wrapper notes the 8/16-bit values at every
 * address an enabled (or just disabled) cheat writes, runs the real ApplyCheats, and for
 * each address whose value actually changed asks the CPU core to drop any translation of
 * that word (psxCpu->Clear), so the patched code is translated again. Unchanged addresses
 * cost nothing, so value cheats that are already in place don't slow anything down.
 *
 * Compiled with the core's flags and headers (see player/build.ps1). */
#include "psxcommon.h"
#include "psxmem.h"
#include "r3000a.h"
#include "cheat.h"

extern Cheat *Cheats;
extern int NumCheats;
extern CheatCode *CheatCodes;

void __real_ApplyCheats(void);

#define MAX_WATCH 2048
static u32 watch_addr[MAX_WATCH];
static u16 watch_val[MAX_WATCH];

void __wrap_ApplyCheats(void)
{
    int n = 0;
    for (int i = 0; i < NumCheats; i++) {
        if (!Cheats[i].Enabled && !Cheats[i].WasEnabled) continue;
        int end = Cheats[i].First + Cheats[i].n;
        for (int j = Cheats[i].First; j < end && n < MAX_WATCH; j++) {
            u8 type = (u8)(CheatCodes[j].Addr >> 24);
            if (type != CHEAT_CONST16 && type != CHEAT_CONST8) continue;
            u32 a = CheatCodes[j].Addr & 0x1ffffe;
            watch_addr[n] = a;
            watch_val[n] = psxMu16(a);
            n++;
        }
    }
    __real_ApplyCheats();
    for (int k = 0; k < n; k++)
        if (psxMu16(watch_addr[k]) != watch_val[k])
            psxCpu->Clear(watch_addr[k] & ~3u, 1);   /* 1 = one 32-bit word */
}
