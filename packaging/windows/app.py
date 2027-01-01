"""インストールした Windows 版の入口。KabuTrainer.exe と KabuTrainerWorker.exe の両方に使う。"""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if sys.argv[1:2] == ["selfcheck"]:  # 組み立てたものの確認用
        from selfcheck import main
    else:
        from kabutrainer.__main__ import main
    sys.exit(main())
