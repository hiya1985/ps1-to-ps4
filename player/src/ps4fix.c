/* PS4 libc fixes, linked with  ld --wrap=fstat --wrap=stat
 *
 * The PS4 kernel fills `struct stat` with a different layout than the OpenOrbis headers
 * expect: on hardware, st_size came back as the file's 512-byte block count (a 611 MB disc
 * image read as 1,193,856 bytes). So after the real call we replace st_size with the
 * size lseek() reports, which doesn't depend on the struct layout. */
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

/* sysconf(_SC_NPROCESSORS_*) returned 200112 on hardware; the threaded GPU sizes itself
 * from it. Games on the PS4 get 6 CPU cores. */
long __real_sysconf(int name);
long __wrap_sysconf(int name)
{
    if (name == _SC_NPROCESSORS_ONLN || name == _SC_NPROCESSORS_CONF) return 6;
    return __real_sysconf(name);
}

int __real_fstat(int fd, struct stat *st);
int __real_stat(const char *path, struct stat *st);

static void fix_size(int fd, struct stat *st)
{
    off_t cur = lseek(fd, 0, SEEK_CUR);
    off_t end = lseek(fd, 0, SEEK_END);
    if (cur >= 0) lseek(fd, cur, SEEK_SET);
    if (end >= 0) st->st_size = end;
}

int __wrap_fstat(int fd, struct stat *st)
{
    int r = __real_fstat(fd, st);
    if (r == 0) fix_size(fd, st);
    return r;
}

int __wrap_stat(const char *path, struct stat *st)
{
    int r = __real_stat(path, st);
    if (r != 0) return r;
    int fd = open(path, O_RDONLY);
    if (fd >= 0) {          /* directories may fail to open: leave them as they are */
        fix_size(fd, st);
        close(fd);
    }
    return r;
}
