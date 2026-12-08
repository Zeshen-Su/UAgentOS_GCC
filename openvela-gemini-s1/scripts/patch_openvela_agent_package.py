#!/usr/bin/env python3
"""Patch an OpenVela packages_ai_agent tree with the Gemini-S1 extension.

The script is idempotent. It copies extension sources into the official package,
adds them to the package Makefile, includes the extension header from
agent_main.c, and registers the provider immediately after tool_registry_init().
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path


def replace_once(text: str, old: str, new: str) -> str:
    if new in text:
        return text
    if old not in text:
        raise RuntimeError(f"patch anchor not found: {old!r}")
    return text.replace(old, new, 1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("agent_package", help="Path to packages_ai_agent")
    parser.add_argument(
        "--project-root",
        default=str(Path(__file__).resolve().parents[1]),
        help="Competition project root",
    )
    args = parser.parse_args()

    project = Path(args.project_root).resolve()
    package = Path(args.agent_package).resolve()
    if not package.exists():
        raise SystemExit(f"packages_ai_agent path not found: {package}")

    ext_src = project / "official_extension" / "gemini_s1_tools.c"
    ext_hdr = project / "official_extension" / "gemini_s1_tools.h"
    if not ext_src.exists() or not ext_hdr.exists():
        raise SystemExit("missing official_extension/gemini_s1_tools.*")

    dst_dir = package / "src" / "tools"
    shutil.copy2(ext_src, dst_dir / "gemini_s1_tools.c")
    shutil.copy2(ext_hdr, dst_dir / "gemini_s1_tools.h")

    makefile = package / "Makefile"
    make_text = makefile.read_text(encoding="utf-8")
    make_text = replace_once(
        make_text,
        "CFLAGS += ${INCDIR_PREFIX}$(APPDIR)/netutils/cjson/cJSON\n",
        "CFLAGS += ${INCDIR_PREFIX}$(APPDIR)/netutils/cjson/cJSON\n"
        "CFLAGS += ${INCDIR_PREFIX}$(APPDIR)/system/uorb\n",
    )
    make_text = replace_once(
        make_text,
        "CSRCS += src/tools/tool_registry.c\n",
        "CSRCS += src/tools/tool_registry.c\nCSRCS += src/tools/gemini_s1_tools.c\n",
    )
    makefile.write_text(make_text, encoding="utf-8")

    cmake = package / "CMakeLists.txt"
    if cmake.exists():
        cmake_text = cmake.read_text(encoding="utf-8")
        cmake_text = replace_once(
            cmake_text,
            "    src/tools/tool_registry.c\n",
            "    src/tools/tool_registry.c\n    src/tools/gemini_s1_tools.c\n",
        )
        cmake_text = replace_once(
            cmake_text,
            "  # cJSON from apps/netutils/cjson\n"
            "  set(CJSON_INC ${NUTTX_APPS_DIR}/netutils/cjson/cJSON)\n",
            "  # cJSON from apps/netutils/cjson\n"
            "  set(CJSON_INC ${NUTTX_APPS_DIR}/netutils/cjson/cJSON)\n"
            "\n"
            "  # uORB sensor topics used by Gemini-S1 local smart-home tools\n"
            "  set(UORB_INC ${NUTTX_APPS_DIR}/system/uorb)\n",
        )
        cmake_text = replace_once(
            cmake_text,
            "    ${CJSON_INC}\n",
            "    ${CJSON_INC}\n    ${UORB_INC}\n",
        )
        cmake.write_text(cmake_text, encoding="utf-8")

    agent_main = package / "src" / "agent_main.c"
    main_text = agent_main.read_text(encoding="utf-8")
    main_text = replace_once(
        main_text,
        '#include "tools/tool_registry.h"\n',
        '#include "tools/tool_registry.h"\n#include "tools/gemini_s1_tools.h"\n',
    )
    main_text = replace_once(
        main_text,
        "        rc = tool_registry_init();\n"
        "        BOOT_LOG_RC(&t0, \"P3\", \"tool_registry_init\", rc);\n",
        "        rc = tool_registry_init();\n"
        "        BOOT_LOG_RC(&t0, \"P3\", \"tool_registry_init\", rc);\n"
        "\n"
        "        gemini_register_smart_home_tools();\n"
        "        tool_registry_invalidate();\n",
    )
    agent_main.write_text(main_text, encoding="utf-8")

    skills_dir = package / "agent_skills"
    skills_dir.mkdir(exist_ok=True)
    shutil.copy2(project / "skills" / "gemini_s1_smart_home.md",
                 skills_dir / "gemini_s1_smart_home.md")

    print(f"Patched OpenVela AI Agent package: {package}")
    print("Added: src/tools/gemini_s1_tools.c")
    print("Added: agent_skills/gemini_s1_smart_home.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
