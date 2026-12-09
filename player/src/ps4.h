/* PS4 system calls used by the player (declared here so we don't depend on exact
 * OpenOrbis header struct layouts). Pattern taken from OrbisKit's compat.h. */
#pragma once
#include <stdint.h>
#include <stddef.h>

typedef void *SceKernelEqueue;
int    sceKernelAllocateDirectMemory(int64_t searchStart, int64_t searchEnd, size_t len,
                                     size_t alignment, int memoryType, int64_t *physAddrOut);
int    sceKernelMapDirectMemory(void **addr, size_t len, int prot, int flags,
                                int64_t directMemoryStart, size_t alignment);
size_t sceKernelGetDirectMemorySize(void);
int    sceKernelCreateEqueue(SceKernelEqueue *eq, const char *name);
int    sceKernelWaitEqueue(SceKernelEqueue eq, void *ev, int num, int *out, void *timeout);
int    sceKernelUsleep(unsigned int usec);
uint64_t sceKernelGetProcessTime(void);

int sceVideoOutOpen(int userId, int busType, int index, const void *param);
int sceVideoOutSetBufferAttribute(void *attr, uint32_t pixelFormat, uint32_t tilingMode,
                                  uint32_t aspectRatio, uint32_t width, uint32_t height,
                                  uint32_t pitchInPixel);
int sceVideoOutRegisterBuffers(int handle, int startIndex, void *const *addresses,
                               int bufferNum, const void *attr);
int sceVideoOutSubmitFlip(int handle, int bufferIndex, int flipMode, int64_t flipArg);
int sceVideoOutAddFlipEvent(SceKernelEqueue eq, int handle, void *udata);
int sceVideoOutSetFlipRate(int handle, int rate);

int sceUserServiceInitialize(void *params);
int sceUserServiceGetInitialUser(int *userId);
int scePadInit(void);
int scePadOpen(int userId, int type, int index, const void *param);
int scePadReadState(int handle, void *data);
int sceSystemServiceHideSplashScreen(void);

#define AUDIO_OUT_USER_SYSTEM 255
#define AUDIO_OUT_PORT_MAIN   0
#define AUDIO_OUT_S16_STEREO  1
int sceAudioOutInit(void);
int sceAudioOutOpen(int userId, int port, int index, uint32_t grain, uint32_t rate, uint32_t format);
int sceAudioOutOutput(int handle, const void *buf);

#define BTN_L3       0x00000002
#define BTN_R3       0x00000004
#define BTN_OPTIONS  0x00000008
#define BTN_UP       0x00000010
#define BTN_RIGHT    0x00000020
#define BTN_DOWN     0x00000040
#define BTN_LEFT     0x00000080
#define BTN_L2       0x00000100
#define BTN_R2       0x00000200
#define BTN_L1       0x00000400
#define BTN_R1       0x00000800
#define BTN_TRIANGLE 0x00001000
#define BTN_CIRCLE   0x00002000
#define BTN_CROSS    0x00004000
#define BTN_SQUARE   0x00008000
#define BTN_TOUCHPAD 0x00100000
