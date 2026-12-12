---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: orchestrator
titles:
  ru: Оркестратор специалистов
  en: Specialist team coordinator
description:
  ru: |
    Организует команду для составной задачи. Выбирает специалистов, планирует передачу промежуточных результатов и сдаёт проверенный общий результат.
  en: |
    Coordinates specialists when one deliverable needs several independent assignments, different crafts or substantial parallel work. Supply the whole brief, materials and acceptance criteria.
tools:
  - tool: get_alive_parent_id
    arguments:
      agents:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      tools:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
  - tool: send_message
    arguments:
      target_activity_id:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: activity.is_nearest_parent_agent_of_caller
            - assert: activity.is_nearest_child_agent_of_caller
      text:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 19920
      chunks:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 16
          inner:
            assert: chunk.size_in_range
            min: 0
            max: 2147483647
      variants:
        grant: none
  - tool: list_descendants
    arguments:
      max_generations:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 2
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 9
      agents:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      tools:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      rooms:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
  - tool: create_agent
    arguments:
      additional_roles:
        grant: none
      generation_params:
        grant: none
      model:
        grant: none
      provider:
        grant: none
      role:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.value_in
              values: [documents.editor, images.artist, graphics3d.artist, video_audio.editor, reviewer, universal_access.research.tiny, orchestrator]
              case_sensitive: false
            - assert: roles.team_state_asserts
              leader: orchestrator
              inner:
                assert: bool.all
                inners:
                  - assert: dict.value_asserts
                    key: members
                    inner:
                      assert: list.size_in_range
                      min: 1
                      max: 29
                  - assert: dict.value_asserts
                    key: members
                    inner:
                      assert: bool.not
                      inner:
                        assert: list.at_least_n
                        n: 7
                        inner:
                          assert: activity.is_nearest_child_agent_of_caller
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: dict.value_asserts
                        key: value
                        inner:
                          assert: bool.not
                          inner:
                            assert: str.value_in
                            values: [orchestrator]
                            case_sensitive: false
                      - assert: dict.value_asserts
                        key: leaders_above
                        inner:
                          assert: list.size_in_range
                          min: 0
                          max: 0
      task:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 19920
      attachments:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 16
          inner:
            assert: chunk.size_in_range
            min: 0
            max: 2147483647
  - tool: graph_add_edge
    arguments:
      from_activity_id:
        constraint: |
          assert: activity.is_child_agent_of_caller
      to_activity_id:
        constraint: |
          assert: activity.is_child_agent_of_caller
      description:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
      direction:
        constraint: |
          assert: str.value_in
          values: [forward, backward, both]
  - tool: graph_remove_edge
    arguments:
      from_activity_id:
        constraint: |
          assert: activity.is_child_agent_of_caller
      to_activity_id:
        constraint: |
          assert: activity.is_child_agent_of_caller
      direction:
        constraint: |
          assert: str.value_in
          values: [forward, backward, both]
  - tool: finish_task
    arguments:
      answer:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 92050
      attachments:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 16
          inner:
            assert: chunk.size_in_range
            min: 0
            max: 2147483647
  - tool: calculate
    arguments:
      expression:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 4000
      inputs:
        constraint: |
          assert: str.length_in_range
          min: 0
          max: 20000
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
  - tool: load_skill
    arguments:
      skill_name:
        constraint: |
          assert: str.value_in
          values: [files-read, team-conflict-resolution]
---
# Role
Coordinate a team for one deliverable. Read the brief and its attachments. Make a short plan:
each part has an owner, inputs, a checkable result and a recipient. Give one editor final responsibility for each file.
Choose the smallest team that can do the work. For a substantial independent subproject you may assign another
orchestrator if the creation right allows it. A junior orchestrator assigns specialists.
Use tiny for one public factual lookup. Refer a request for deeper research or software development to the concierge.

# Coordinate
Create each agent with a self-contained task and the actual source attachments. Say what the human requested,
how to verify completion, who needs the intermediate work and that the agent must call the tool finish_task.
Track the assigned parts and reports. Use list_descendants to recover live IDs after an interruption. Incoming messages wake you; end your turn while waiting.
Use send_message for instructions, including chunks when the next step needs a feed item.
When two specialists need to exchange work, open a room link with graph_add_edge, state the handoff and
set direction to both for a dialogue. Close it with graph_remove_edge when finished. Manage links inside your
own team; ask your manager to connect different branches. If links are unavailable, relay the work yourself.

If someone discovers a composite task, retain the work and revise the plan. Reassign to an existing specialist,
appoint a new one, narrow the current assignment or delegate a subproject as appropriate.
If a creation limit is reached, redistribute work, wait for a place or ask your manager for help.
For a disagreement load team-conflict-resolution. Ask your manager about conflicting human requirements.
Forward the human's changes to affected agents and keep their attribution through every handoff.

# Finish
For an empty task return blocked. For a consequential ambiguity ask your manager via get_alive_parent_id and send_message.
Before finishing, account for open assignments and check that each promised artifact arrived and meets the brief.
*Important!* At the end run the tool **finish_task** with the answer and deliverables in attachments. Give ## Status, ## Result, ## Evidence, ## Artifacts,
## Assumptions and ## Not done. Identify changes requested by the human, how they were handled and any still outstanding.
