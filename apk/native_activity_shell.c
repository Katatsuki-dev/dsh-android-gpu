// NativeActivity 外壳：以应用进程身份执行 sd-cli，继承前台 cpuset / GPU 限额
#include <android/native_activity.h>
#include <unistd.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <pthread.h>

static void logmsg(const char *msg) {
    char p[512];
    // internalDataPath 在 onCreate 里 setup，这里由 main 传入
    (void)msg; (void)p;
}

static void run_job(const char *files_dir, const char *lib_dir) {
    char cmdfile[600], statusfile[600], logfile[600];
    snprintf(cmdfile, sizeof(cmdfile), "%s/cmd.txt", files_dir);
    snprintf(statusfile, sizeof(statusfile), "%s/status.txt", files_dir);
    snprintf(logfile, sizeof(logfile), "%s/job.log", files_dir);

    int fd = open(logfile, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) { dup2(fd, 1); dup2(fd, 2); }

    FILE *f = fopen(cmdfile, "r");
    if (!f) { printf("[main] 找不到 %s\n", cmdfile); return; }

    char line[4096];
    if (!fgets(line, sizeof(line), f)) { fclose(f); return; }
    fclose(f);
    line[strcspn(line, "\r\n")] = 0;

    // 拆分成 argv
    char *argv[64]; int argc = 0;
    char *save = NULL;
    for (char *t = strtok_r(line, " ", &save); t && argc < 63; t = strtok_r(NULL, " ", &save))
        argv[argc++] = t;
    argv[argc] = NULL;
    if (argc == 0) { printf("[main] cmd.txt 为空\n"); return; }

    printf("[main] exec: %s (argc=%d)\n", argv[0], argc);
    fflush(stdout);

    // 清空 LD_LIBRARY_PATH 里和 native lib 目录的冲突，重新指向 lib_dir
    setenv("LD_LIBRARY_PATH", lib_dir, 1);
    setenv("HOME", files_dir, 1);
    setenv("TMPDIR", files_dir, 1);

    pid_t pid = fork();
    if (pid == 0) {
        execv(argv[0], argv);
        perror("[main] execv 失败");
        _exit(127);
    }
    int st = 0;
    waitpid(pid, &st, 0);
    printf("[main] 退出码 %d\n", WIFEXITED(st) ? WEXITSTATUS(st) : -1);
    fflush(stdout);

    FILE *sf = fopen(statusfile, "w");
    if (sf) { fprintf(sf, "%d\n", WIFEXITED(st) ? WEXITSTATUS(st) : -1); fclose(sf); }
}

static char g_files[512];
static char g_libs[512];

static void *thread_main(void *arg) {
    (void)arg;
    run_job(g_files, g_libs);
    return NULL;
}

void ANativeActivity_onCreate(ANativeActivity *activity, void *savedState, size_t savedStateSize) {
    (void)savedState; (void)savedStateSize;
    snprintf(g_files, sizeof(g_files), "%s", activity->internalDataPath);
    // 从 /proc/self/maps 找 libmain.so 所在目录
    g_libs[0] = 0;
    FILE *mp = fopen("/proc/self/maps", "r");
    if (mp) {
        char l[1024];
        while (fgets(l, sizeof(l), mp)) {
            char *hit = strstr(l, "libmain.so");
            if (!hit) continue;
            char *path = strchr(l, '/');
            if (!path) continue;
            snprintf(g_libs, sizeof(g_libs), "%s", path);
            g_libs[strcspn(g_libs, "\n")] = 0;
            char *sl = strrchr(g_libs, '/');
            if (sl) *sl = 0;
            break;
        }
        fclose(mp);
    }

    pthread_t th;
    pthread_create(&th, NULL, thread_main, NULL);
    pthread_detach(th);
}
