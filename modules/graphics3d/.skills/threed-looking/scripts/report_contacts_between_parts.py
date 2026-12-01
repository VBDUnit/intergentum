# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Look up mechanical contact warnings and distinguish them from verified touching.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

# The absence of a warning does not establish a contact; use analyze_model for measured contacts.
issues = [item for item in m3d.check_findings() if item["code"] in ["INTERPENETRATION","FLOATING"]]
print("Contact warnings:", len(issues))
for issue in issues[:8]:
    print(issue["objects"], issue["text"])
