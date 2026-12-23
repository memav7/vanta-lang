// Measure a fresh child from a small native launcher, not the Python parent's
// potentially large pre-exec RSS high-water mark.
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

int main(int argc, char** argv) {
    if (argc < 3) return 125;
    const auto start = std::chrono::steady_clock::now();
    auto child = fork();
    if (child < 0) return 125;
    if (child == 0) {
        execvp(argv[2], argv+2);
        _exit(127);
    }
    int status;
    struct rusage usage{};
    pid_t waited;
    do { waited=wait4(child,&status,0,&usage); } while(waited<0 && errno==EINTR);
    if (waited!=child) return 125;
    const auto ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
    auto output=std::fopen(argv[1],"w");
    if (!output) return 125;
    int ret=std::fprintf(output,"%.9f %ld\n",ms,usage.ru_maxrss);
    if (std::fclose(output) || ret<0) return 125;
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128+WTERMSIG(status);
    return 125;
}
