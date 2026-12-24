"""Build the complete ESP-IDF application, then create ESPHome factory/OTA files."""
import argparse
import json
import shutil
import subprocess

from offline_configure import APP, IDF_PYTHON, NINJA, OUT, offline_env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-j", "--jobs", type=int, default=8)
    parser.add_argument("--kernel-only", action="store_true",
                        help="Regression test the exact esp_nn.h include path without packaging")
    args = parser.parse_args()
    build = APP / "build"
    cmd = [str(NINJA), "-C", str(build), "-j", str(args.jobs)]
    if args.kernel_only:
        cmd.append("esp-idf/espressif__esp-tflite-micro/CMakeFiles/"
                   "__idf_espressif__esp-tflite-micro.dir/tensorflow/lite/micro/kernels/esp_nn/conv.cc.obj")
    else:
        sdkconfig = set((APP / "sdkconfig.native-node-validation").read_text().splitlines())
        required = ("CONFIG_SPIRAM_MODE_OCT", "CONFIG_SPIRAM_SPEED_80M",
                    "CONFIG_SPIRAM_FETCH_INSTRUCTIONS", "CONFIG_SPIRAM_RODATA",
                    "CONFIG_MBEDTLS_EXTERNAL_MEM_ALLOC")
        if not {f"{flag}=y" for flag in required} <= sdkconfig:
            raise SystemExit("Audited PSRAM/TLS settings missing from resolved sdkconfig")
    log = OUT / ("offline-kernel.log" if args.kernel_only else "offline-build.log")
    with log.open("w") as output:
        result = subprocess.run(cmd, env=offline_env(), cwd=APP,
                                stdout=output, stderr=subprocess.STDOUT, check=False)
    print(f"Offline Ninja exit {result.returncode}; log {log}", flush=True)
    if result.returncode or args.kernel_only:
        return result.returncode

    config = json.loads((build / "flasher_args.json").read_text())
    layout = config["flash_files"]
    app = build / config["app"]["file"]
    if not app.is_file() or config["app"]["offset"] not in layout:
        raise SystemExit("Missing application or its flash offset in the generated layout")
    shutil.copyfile(app, build / "firmware.ota.bin")
    files = [item for pair in sorted(layout.items(), key=lambda p: int(p[0], 0)) for item in pair]
    esptool = [str(IDF_PYTHON), "-m", "esptool", "--chip", "esp32s3"]
    subprocess.run(esptool + ["merge_bin", "-o", "firmware.factory.bin",
                              *config["write_flash_args"], *files],
                   env=offline_env(), cwd=build, check=True)
    subprocess.run(esptool + ["image_info", "firmware.ota.bin"],
                   env=offline_env(), cwd=build, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
