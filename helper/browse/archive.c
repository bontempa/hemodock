// Narrow libarchive bindings. Never extract or pass a source entry to a writer.
#define _GNU_SOURCE
#include <archive.h>
#include <archive_entry.h>
#include <locale.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>

extern int hb_read(int fd,uint8_t *out,size_t n);
extern int hb_write_all(int fd,const uint8_t *p,size_t n);

enum { BLOCK=65536, PATH_LIMIT=16384, HEADER_BUDGET=2*1024*1024,
       HEADER_WINDOW=HEADER_BUDGET+BLOCK, TAR_BLOCK=512 };
static struct archive *source,*sink,*compressor;
static struct archive_entry *current;
static uint8_t input[BLOCK];
static size_t header_left;
static int reading_header;
static uint8_t lookback[HEADER_WINDOW];
static uint64_t received;
static int negative_zero;
static uint8_t *output_header;
static size_t output_used;

// Observe an already accepted, uncompressed tar header span. This is not an
// archive reader: it recognizes only extension framing and selected exact PAX
// keys. Libarchive still owns header validation, names and file data.
struct pax_view { const uint8_t *bytes; size_t capacity; };
struct pax_field { uint64_t start, end; };
static unsigned get(struct pax_view v,uint64_t i) { return v.bytes[i%v.capacity]; }
static int matches(struct pax_view v,uint64_t at,const char *s) {
    for (;*s;s++,at++) if (get(v,at)!=(unsigned char)*s) return 0;
    return 1;
}
static uint64_t extension_size(struct pax_view v,uint64_t p) {
    uint64_t n=0;
    if (get(v,p)==128) { // Positive base-256 tar size.
        for (unsigned i=1;i<12;i++) {
            n=n*256+get(v,p+i);
            if (n>HEADER_WINDOW) return UINT64_MAX;
        }
    } else {
        unsigned i=0;
        while (i<12 && get(v,p+i)==' ') i++;
        while (i<12 && get(v,p+i)>='0' && get(v,p+i)<='7') {
            n=n*8+get(v,p+i++)-'0';
            if (n>HEADER_WINDOW) return UINT64_MAX;
        }
        while (i<12 && (get(v,p+i)==0 || get(v,p+i)==' ')) i++;
        if (i!=12) return UINT64_MAX;
    }
    return n;
}
static struct pax_field pax_value(struct pax_view v,uint64_t start,uint64_t end,const char *key) {
    struct pax_field field={0,0};
    size_t key_len=strlen(key);
    for (uint64_t p=start;end-p>=TAR_BLOCK;) {
        unsigned kind=get(v,p+156);
        if (kind!='x' && kind!='X' && kind!='g' && kind!='L' && kind!='K' && kind!='A' && kind!='V') break;
        uint64_t size=extension_size(v,p+124);
        if (size==UINT64_MAX) break;
        p+=TAR_BLOCK;
        uint64_t padded=(size+TAR_BLOCK-1)/TAR_BLOCK*TAR_BLOCK;
        if (padded>end-p) break;
        if (kind=='x' || kind=='X') {
            for (uint64_t at=p,limit=p+size;at<limit;) {
                uint64_t body=at,n=0;
                while (body<limit && get(v,body)>='0' && get(v,body)<='9') {
                    n=n*10+get(v,body++)-'0';
                    if (n>limit-at) break;
                }
                if (n>limit-at || n<=body-at+1 || get(v,body)!=' ' || get(v,at+n-1)!='\n') break;
                body++;
                if (at+n-1-body>=key_len && matches(v,body,key))
                    field=(struct pax_field){body+key_len,at+n-1};
                at+=n;
            }
        }
        p+=padded;
    }
    return field;
}
static int negative_fraction(struct pax_view v,struct pax_field f,unsigned whole,long nsec) {
    if (f.end-f.start<4 || get(v,f.start)!='-' || get(v,f.start+1)!=whole) return 0;
    uint64_t p=f.start+2;
    if (whole=='0') while (p<f.end && get(v,p)=='0') p++;
    if (p+1>=f.end || get(v,p++)!='.') return 0;
    long fraction=0,place=100000000;
    for (;p<f.end;p++) {
        unsigned digit=get(v,p)-'0';
        if (digit>9) return 0;
        fraction+=digit*place;
        place/=10;
    }
    return fraction==nsec && fraction!=0;
}

static int wire(uint8_t type,const void *p,uint32_t n) {
    uint8_t h[5]={type,n>>24,n>>16,n>>8,n};
    return hb_write_all(1,h,5) || hb_write_all(1,p,n) ? -1 : 0;
}
static int exact(uint8_t *p,size_t n) {
    while (n) {
        int k=hb_read(0,p,n);
        if (k<=0) return -1;
        p+=k; n-=k;
    }
    return 0;
}
static la_ssize_t feed(struct archive *a,void *ctx,const void **out) {
    (void)ctx;
    uint32_t want=sizeof input;
    if (reading_header && header_left<want) want=(uint32_t)header_left;
    uint8_t n[4]={want>>24,want>>16,want>>8,want};
    if (!want || wire('I',n,4) || exact(n,4)) goto bad;
    uint32_t got=((uint32_t)n[0]<<24)|((uint32_t)n[1]<<16)|((uint32_t)n[2]<<8)|n[3];
    if (got>want || exact(input,got)) goto bad;
    if (got) {
        if (received>INT64_MAX-(uint64_t)got) goto bad;
        size_t at=received%HEADER_WINDOW,first=HEADER_WINDOW-at;
        if (first>got) first=got;
        memcpy(lookback+at,input,first);
        memcpy(lookback,input+first,got-first);
        received+=got;
    }
    if (reading_header) header_left-=got;
    *out=input;
    return got;
 bad:
    archive_set_error(a,0,"Invalid or oversized input stream");
    return -1;
}
static la_ssize_t emit(struct archive *a,void *ctx,const void *data,size_t n) {
    (void)ctx;
    const uint8_t *p=data;
    for (size_t i=0;i<n;) {
        size_t k=n-i>BLOCK ? BLOCK : n-i;
        if (wire('B',p+i,(uint32_t)k)) {
            archive_set_error(a,0,"Output stream closed"); return -1;
        }
        i+=k;
    }
    return (la_ssize_t)n;
}
// Defense in depth for allocations that libarchive may attempt before the
// input callback runs. The container separately has a resident-memory limit.
int hb_a_limit(void) {
    struct rlimit lim;
    if (getrlimit(RLIMIT_AS,&lim)) return -1;
    if (lim.rlim_cur>128*1024*1024) lim.rlim_cur=128*1024*1024;
    return setrlimit(RLIMIT_AS,&lim);
}
int hb_a_input(void) {
    if (source || !setlocale(LC_CTYPE,"C.UTF-8")) return -1;
    source=archive_read_new();
    if (!source || archive_read_support_filter_none(source)!=ARCHIVE_OK ||
        archive_read_support_format_tar(source)!=ARCHIVE_OK) return -1;
    reading_header=1; header_left=HEADER_BUDGET;
    int rc=archive_read_open(source,NULL,NULL,feed,NULL);
    reading_header=0;
    return rc;
}
static void put64(uint8_t *p,uint64_t n) { for (unsigned i=0;i<8;i++) p[i]=(uint8_t)(n>>(8*i)); }
// Go's Engine archive can put raw filesystem bytes in a PAX path without
// hdrcharset=BINARY. Libarchive retains those original bytes after a failed
// UTF-8 conversion. Only admit that specific warning, and only with a raw
// value that actually contains non-ASCII bytes. Other warnings stay fatal.
static int opaque_name_warning(void) {
    const char *error=archive_error_string(source), *field=NULL;
    if (!error || !current) return 0;
    // libarchive 3.7 adds a final period and calls the link field Linkname;
    // 3.8 uses Linkpath and omits the period. Match only these exact variants.
    if (!strcmp(error,"Pathname can't be converted from UTF-8 to current locale") ||
        !strcmp(error,"Pathname can't be converted from UTF-8 to current locale."))
        field=archive_entry_pathname(current);
    else if (!strcmp(error,"Linkpath can't be converted from UTF-8 to current locale") ||
        !strcmp(error,"Linkname can't be converted from UTF-8 to current locale.")) {
        field=archive_entry_symlink(current);
        if (!field) field=archive_entry_hardlink(current);
    }
    if (!field) return 0;
    for (size_t i=0;i<PATH_LIMIT && field[i];i++) if ((unsigned char)field[i]>=128) return 1;
    return 0;
}
int hb_a_next(uint8_t *out,size_t len) {
    if (!source || len!=56) return -1;
    if (current && archive_read_data_skip(source)!=ARCHIVE_OK) return -1;
    current=NULL;
    negative_zero=0;
    int64_t start=archive_filter_bytes(source,0);
    reading_header=1; header_left=HEADER_BUDGET;
    int rc=archive_read_next_header(source,&current);
    reading_header=0;
    if (rc==ARCHIVE_WARN && opaque_name_warning()) rc=ARCHIVE_OK;
    if (rc!=ARCHIVE_OK) { current=NULL; return rc==ARCHIVE_EOF ? 0 : -1; }
    int signed_zero=!archive_entry_mtime(current) && archive_entry_mtime_nsec(current)>0;
    const char *link=archive_entry_symlink(current);
    int missing_symlink=archive_entry_filetype(current)==AE_IFLNK && (!link || !*link);
    if (signed_zero || missing_symlink) {
        // With the uncompressed filter, byte offsets identify this member's
        // extension chain, not a substring of its data or a preceding header.
        int64_t end=archive_filter_bytes(source,0);
        if (start<0 || end<start || (uint64_t)end>received || received-(uint64_t)start>HEADER_WINDOW) return -1;
        struct pax_view v={lookback,sizeof lookback};
        if (signed_zero)
            negative_zero=negative_fraction(v,pax_value(v,start,end,"mtime="),'0',archive_entry_mtime_nsec(current));
        // libarchive 3.7 drops a local PAX linkpath when the fixed-width
        // legacy link field is empty. Restore only a bounded exact target
        // for a header already identified as a symlink; never follow it.
        if (missing_symlink) {
            struct pax_field f=pax_value(v,start,end,"linkpath=");
            size_t n=f.end-f.start;
            if (n>PATH_LIMIT) return -1;
            if (n) {
                char target[PATH_LIMIT+1];
                for (size_t i=0;i<n;i++) {
                    unsigned c=get(v,f.start+i);
                    if (!c) return -1;
                    target[i]=(char)c;
                }
                target[n]=0;
                archive_entry_copy_symlink(current,target);
            }
        }
    }
    const char *path=archive_entry_pathname(current);
    if (!path || strnlen(path,PATH_LIMIT+1)>PATH_LIMIT) return -1;
    int type=archive_entry_filetype(current);
    uint64_t kind=archive_entry_hardlink(current)?'s':type==AE_IFREG?'f':type==AE_IFDIR?'d':type==AE_IFLNK?'l':'s';
    int64_t size=archive_entry_size(current);
    if (size<0) return -1;
    uint64_t values[]={kind,(uint64_t)size,(uint64_t)archive_entry_uid(current),(uint64_t)archive_entry_gid(current),
        archive_entry_perm(current),(uint64_t)archive_entry_mtime(current),(uint64_t)archive_entry_mtime_nsec(current)};
    for (size_t i=0;i<7;i++) put64(out+8*i,values[i]);
    return 1;
}
int hb_a_text(int which,uint8_t *out,size_t cap) {
    if (!current) return -1;
    const char *s=NULL;
    switch (which) {
    case 0: s=archive_entry_pathname(current); break;
    case 1: s=archive_entry_symlink(current); if (!s) s=archive_entry_hardlink(current); break;
    }
    if (!s) return 0;
    size_t n=strnlen(s,cap+1);
    if (n>cap) return -1;
    memcpy(out,s,n); return (int)n;
}
int hb_a_read(uint8_t *out,size_t cap) {
    if (!current || !source || cap>BLOCK) return -1;
    return (int)archive_read_data(source,out,cap);
}
static la_ssize_t relay(struct archive *a,void *ctx,const void *data,size_t n) {
    (void)ctx;
    if (output_header) {
        if (n>HEADER_WINDOW-output_used) {
            archive_set_error(a,0,"PAX output header too large");
            return -1;
        }
        memcpy(output_header+output_used,data,n); output_used+=n;
        return n;
    }
    return archive_write_data(compressor,data,n);
}
int hb_a_output(void) {
    if (sink) return -1;
    sink=archive_write_new(); compressor=archive_write_new();
    if (!sink || !compressor || archive_write_set_format_pax(sink)!=ARCHIVE_OK ||
        archive_write_set_format_option(sink,"pax","hdrcharset","BINARY")!=ARCHIVE_OK ||
        archive_write_set_bytes_per_block(sink,0)!=ARCHIVE_OK ||
        archive_write_set_format_raw(compressor)!=ARCHIVE_OK ||
        archive_write_add_filter_gzip(compressor)!=ARCHIVE_OK ||
        archive_write_set_filter_option(compressor,"gzip","compression-level","1")!=ARCHIVE_OK ||
        archive_write_set_bytes_in_last_block(compressor,1)!=ARCHIVE_OK ||
        archive_write_open(compressor,NULL,NULL,emit,NULL)!=ARCHIVE_OK) return -1;
    struct archive_entry *stream=archive_entry_new();
    if (!stream) return -1;
    archive_entry_set_pathname(stream,"archive.tar");
    archive_entry_set_filetype(stream,AE_IFREG);
    int rc=archive_write_header(compressor,stream); // Raw format has no size field.
    archive_entry_free(stream);
    return rc==ARCHIVE_OK ? archive_write_open(sink,NULL,NULL,relay,NULL) : rc;
}
static int text(char dst[PATH_LIMIT+1],const uint8_t *p,size_t n) {
    if (n>PATH_LIMIT || (n && memchr(p,0,n))) return -1;
    if (n) memcpy(dst,p,n);
    dst[n]=0;
    return 0;
}
int hb_a_header(const uint8_t *name,size_t n,int kind,int copy,uint64_t size,uint64_t uid,uint64_t gid,uint32_t mode,
                int64_t seconds,const uint8_t *link,size_t m) {
    char path[PATH_LIMIT+1], target[PATH_LIMIT+1];
    if (!sink || !n || text(path,name,n) || text(target,link,m) || (copy && !current) ||
        uid>INT64_MAX || gid>INT64_MAX || size>INT64_MAX) return -1;
    int type=kind=='f'?AE_IFREG:kind=='d'?AE_IFDIR:kind=='l'?AE_IFLNK:0;
    if (!type) return -1;
    struct archive_entry *e=archive_entry_new();
    if (!e) return -1;
    archive_entry_set_pathname(e,path);
    archive_entry_set_filetype(e,type);
    archive_entry_set_perm(e,mode);
    archive_entry_set_uid(e,uid);
    archive_entry_set_gid(e,gid);
    archive_entry_set_size(e,kind=='f'?size:0);
    long nsec=copy?archive_entry_mtime_nsec(current):0;
    int correct=copy && negative_zero;
    archive_entry_set_mtime(e,correct?-1:seconds,nsec);
    if (copy) {
        archive_entry_set_uname(e,archive_entry_uname(current));
        archive_entry_set_gname(e,archive_entry_gname(current));
    }
    if (kind=='l') archive_entry_set_symlink(e,target);
    if (correct) {
        output_header=malloc(HEADER_WINDOW);
        if (!output_header) { archive_entry_free(e); return -1; }
        output_used=0;
    }
    int rc=archive_write_header(sink,e);
    archive_entry_free(e);
    if (correct) {
        // The writer cannot express signed zero. It wrote a fresh -1.xxx
        // field of identical width; patch its digit before compression. PAX
        // payload bytes are not covered by the tar header checksum.
        struct pax_view v={output_header,HEADER_WINDOW};
        struct pax_field f=pax_value(v,0,output_used,"mtime=");
        if (rc==ARCHIVE_OK && negative_fraction(v,f,'1',nsec)) {
            output_header[f.start+1]='0';
            if (archive_write_data(compressor,output_header,output_used)!=(la_ssize_t)output_used) rc=-1;
        } else rc=-1;
        free(output_header); output_header=NULL;
    }
    return rc;
}
int hb_a_write(const uint8_t *p,size_t n) {
    if (!sink || n>BLOCK) return -1;
    while (n) {
        la_ssize_t got=archive_write_data(sink,p,n);
        if (got<=0) return -1;
        p+=got; n-=(size_t)got;
    }
    return 0;
}
int hb_a_finish(void) { return sink ? archive_write_finish_entry(sink) : -1; }
int hb_a_end(void) {
    if (!sink) return -1;
    int rc=archive_write_close(sink);
    int released=archive_write_free(sink);
    sink=NULL;
    int zipped=archive_write_free(compressor);
    compressor=NULL;
    return rc==ARCHIVE_OK && released==ARCHIVE_OK && zipped==ARCHIVE_OK ? 0 : -1;
}
