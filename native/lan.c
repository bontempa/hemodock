// Linux only. Never derive the peer or subnet from HTTP headers.
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>

uint64_t hemodock_peer(int32_t fd, uint8_t *buf, size_t len) {
    struct sockaddr_storage addr = {0};
    socklen_t n = sizeof addr;
    if (getpeername(fd, (struct sockaddr *)&addr, &n)) return 0;
    const void *ip;
    if (addr.ss_family == AF_INET) ip = &((struct sockaddr_in *)&addr)->sin_addr;
    else if (addr.ss_family == AF_INET6) ip = &((struct sockaddr_in6 *)&addr)->sin6_addr;
    else return 0;
    return inet_ntop(addr.ss_family, ip, (char *)buf, len) ? strlen((char *)buf) : 0;
}

// Do not rely on the bind alone: Linux can be configured to route loopback traffic.
int32_t hemodock_local(int32_t fd) {
    struct sockaddr_in local = {0}, peer = {0};
    socklen_t l = sizeof local, p = sizeof peer;
    return getsockname(fd, (struct sockaddr *)&local, &l) == 0 && l == sizeof local &&
           local.sin_family == AF_INET && local.sin_addr.s_addr == htonl(INADDR_LOOPBACK) &&
           getpeername(fd, (struct sockaddr *)&peer, &p) == 0 && p == sizeof peer &&
           peer.sin_family == AF_INET && peer.sin_addr.s_addr == htonl(INADDR_LOOPBACK);
}

static int usable(uint32_t ip, uint32_t mask) {
    uint32_t host = ip & ~mask;
    return host != 0 && host != ~mask &&
        ((ip >> 24) == 10 || (ip >> 20) == 0xac1 || (ip >> 16) == 0xc0a8);
}

static int assigned(const char *dev, uint32_t addr, uint32_t mask) {
    struct ifaddrs *list = NULL;
    if (getifaddrs(&list) != 0) return 0;
    int found = 0;
    for (struct ifaddrs *i = list; i; i = i->ifa_next) {
        if (!i->ifa_name || strcmp(dev, i->ifa_name) || !i->ifa_addr ||
            i->ifa_addr->sa_family != AF_INET ||
            ((struct sockaddr_in *)i->ifa_addr)->sin_addr.s_addr != addr) continue;
        found = (i->ifa_flags & IFF_UP) && (i->ifa_flags & IFF_BROADCAST) &&
            !(i->ifa_flags & (IFF_LOOPBACK | IFF_POINTOPOINT)) &&
            i->ifa_netmask && i->ifa_netmask->sa_family == AF_INET &&
            ((struct sockaddr_in *)i->ifa_netmask)->sin_addr.s_addr == htonl(mask);
        break;
    }
    freeifaddrs(list);
    return found;
}

int32_t hemodock_lan(int32_t fd, const uint8_t *addr, size_t n,
                     const uint8_t *network, size_t len, int32_t listener) {
    char text[INET_ADDRSTRLEN] = {0}, dev[IFNAMSIZ] = {0};
    if (!n || n >= sizeof text || len < 4 || len > sizeof dev + 2 ||
        memchr(addr, 0, n) || memchr(network, 0, len) || network[len-3] != '/' ||
        network[len-2] < '0' || network[len-2] > '9' ||
        network[len-1] < '0' || network[len-1] > '9') return 0;
    unsigned prefix = (network[len-2]-'0')*10 + network[len-1]-'0';
    if (prefix < 16 || prefix > 30) return 0;
    uint32_t mask = UINT32_MAX << (32-prefix);
    memcpy(dev, network, len-3);
    memcpy(text, addr, n);
    struct in_addr ip;
    if (inet_pton(AF_INET, text, &ip) != 1 || !usable(ntohl(ip.s_addr), mask) ||
        !assigned(dev, ip.s_addr, mask)) return 0;

    if (listener == 2) return fd == -1;  // preflight before listen

    struct sockaddr_in local = {0}, peer = {0};
    socklen_t size = sizeof local;
    if (getsockname(fd, (struct sockaddr *)&local, &size) || size != sizeof local ||
        local.sin_family != AF_INET || local.sin_addr.s_addr != ip.s_addr) return 0;
    if (listener == 1)
        return setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, dev, strlen(dev)+1) == 0;

    // Check device inheritance too: a connection may have queued before setsockopt.
    char bound[IFNAMSIZ] = {0};
    size = sizeof bound;
    if (listener != 0 || getsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, bound, &size) ||
        size != strlen(dev)+1 || memcmp(bound, dev, size)) return 0;
    size = sizeof peer;
    if (getpeername(fd, (struct sockaddr *)&peer, &size) || size != sizeof peer ||
        peer.sin_family != AF_INET) return 0;
    uint32_t remote = ntohl(peer.sin_addr.s_addr);
    return usable(remote, mask) && remote != ntohl(ip.s_addr) &&
           (remote & mask) == (ntohl(ip.s_addr) & mask);
}
// Called only in the short-lived verifier child. Anonymous private files
// disappear on exit, including timeout, exec failure and abrupt termination.
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
static int verify_file(const uint8_t *bytes, size_t len, int target) {
    int fd = memfd_create("verify", MFD_CLOEXEC);
    if (fd < 0 || fd == target || fchmod(fd, 0600) ||
        write(fd, bytes, len) != (ssize_t)len || lseek(fd, 0, SEEK_SET) ||
        dup2(fd, target) < 0) return 0;
    close(fd);
    return 1;
}

int32_t hemodock_verify(const uint8_t *key, size_t nk, const uint8_t *sig,
                        size_t ns, const uint8_t *data, size_t nd) {
    if (!verify_file(key, nk, 100) || !verify_file(sig, ns, 101) ||
        !verify_file(data, nd, 102)) return -1;
    execlp("openssl", "openssl", "dgst", "-sha256", "-keyform", "DER",
           "-verify", "/proc/self/fd/100", "-signature", "/proc/self/fd/101",
           "/proc/self/fd/102", (char *)NULL);
    return -1;
}
