// Test-only LD_PRELOAD adapter. Real TCP loopback sockets and SO_BINDTODEVICE;
// present a fictional /22 to hemodock. No listener can bind outside loopback.
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <sys/syscall.h>
#include <unistd.h>

#define LOCAL 0x0a140407u  // 10.20.4.7
static struct sockaddr_in ip = {.sin_family = AF_INET}, mask = {.sin_family = AF_INET};
static struct ifaddrs nic = {.ifa_name = "lo", .ifa_flags = IFF_UP | IFF_BROADCAST,
    .ifa_addr = (struct sockaddr *)&ip, .ifa_netmask = (struct sockaddr *)&mask};

int getifaddrs(struct ifaddrs **out) {
    ip.sin_addr.s_addr = htonl(LOCAL);
    mask.sin_addr.s_addr = htonl(0xfffffc00u);
    *out = &nic;
    return 0;
}
void freeifaddrs(struct ifaddrs *unused) { (void)unused; }

int bind(int fd, const struct sockaddr *addr, socklen_t len) {
    if (addr->sa_family != AF_INET || len != sizeof(struct sockaddr_in)) return -1;
    struct sockaddr_in a = *(const struct sockaddr_in *)addr;
    if (a.sin_addr.s_addr == htonl(LOCAL)) a.sin_addr.s_addr = htonl(0x7f000002u);
    else if (a.sin_addr.s_addr != htonl(INADDR_LOOPBACK)) return -1;
    return syscall(SYS_bind, fd, &a, len);
}

int getsockname(int fd, struct sockaddr *addr, socklen_t *len) {
    int rc = syscall(SYS_getsockname, fd, addr, len);
    if (!rc && addr->sa_family == AF_INET && ((struct sockaddr_in *)addr)->sin_addr.s_addr == htonl(0x7f000002u))
        ((struct sockaddr_in *)addr)->sin_addr.s_addr = htonl(LOCAL);
    return rc;
}

int getpeername(int fd, struct sockaddr *addr, socklen_t *len) {
    int rc = syscall(SYS_getpeername, fd, addr, len);
    if (rc || addr->sa_family != AF_INET) return rc;
    struct sockaddr_in local;
    socklen_t size = sizeof local;
    if (getsockname(fd, (struct sockaddr *)&local, &size) != 0) return -1;
    if (local.sin_addr.s_addr == htonl(INADDR_LOOPBACK)) return 0;
    struct sockaddr_in *p = (struct sockaddr_in *)addr;
    // 127.0.X.Y represents 10.20.X.Y. A separate source simulates lookup failure.
    uint32_t src = ntohl(p->sin_addr.s_addr);
    if (src == 0x7f000001u) return -1;
    p->sin_addr.s_addr = htonl(0x0a140000u | (src & 0xffff));
    return 0;
}
