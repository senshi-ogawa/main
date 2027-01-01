"""インストールした Windows 版の入口。KabuTrainer.exe と KabuTrainerWorker.exe の両方に使う。"""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    for stream in (sys.stdout, sys.stderr):  # 画面用の exe にはない。日本語の Windows でも、画面側は UTF-8 で読む
        if stream is not None:
            stream.reconfigure(encoding="utf-8", errors="replace")
    if sys.argv[1:2] == ["selfcheck"]:  # 組み立てたものの確認用
        from selfcheck import main
    else:
        from kabutrainer.__main__ import main
    sys.exit(main())
