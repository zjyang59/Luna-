import json
import os
import shutil
import subprocess
import textwrap
import unittest
from pathlib import Path

from review_commit import default_ast_checker_container
from rule_recall import _ensure_docker_ast_checker


SKILL_ROOT = Path(__file__).resolve().parents[2]
DOCKER_AST_ROOT = Path(os.environ.get("CPP_REVIEW_AST_TEST_ROOT", "/data/yangziji/ast"))
DOCKER_WORKSPACE = DOCKER_AST_ROOT / "workspaces" / "business-cpp-rule-test"
CONTAINER_WORKSPACE = "/workspace/workspaces/business-cpp-rule-test"
AST_CHECKER_CONTAINER = default_ast_checker_container()


class AstGrepBusinessCppRuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        warnings = []
        try:
            _ensure_docker_ast_checker(AST_CHECKER_CONTAINER, "", "0.42.1", warnings)
        except Exception as exc:
            raise unittest.SkipTest(
                f"{AST_CHECKER_CONTAINER} docker container with ast-grep is unavailable: {exc}"
            )

        if DOCKER_WORKSPACE.exists():
            try:
                shutil.rmtree(DOCKER_WORKSPACE)
            except OSError as exc:
                raise unittest.SkipTest(
                    f"docker ast-grep workspace is not cleanable: {DOCKER_WORKSPACE}: {exc}"
                )
        DOCKER_WORKSPACE.mkdir(parents=True)
        (DOCKER_WORKSPACE / "sgconfig.yml").write_text("ruleDirs:\n  - rules\n", encoding="utf-8")
        shutil.copytree(SKILL_ROOT / "ast-grep" / "rules", DOCKER_WORKSPACE / "rules")
        (DOCKER_WORKSPACE / "sample.cpp").write_text(
            textwrap.dedent(
                r'''
                #include <map>
                #include <string>
                #include <vector>

                void demo() {
                  HandleEventStartNotify(notify);
                  storage.MarkProcessed(event_key);
                  UpdateUserProfile(uid, profile);
                  MaskPhone(profile.phone());
                  UseGiftCouponsByGiftId(req, res);
                  CallRepairService(repair_req);
                  ParseGiftGrayConfig(json);
                  JsonStringToMessage(raw_config, &gift_config);
                  SendGift(seq_id, from_uid, to_uid, room_id, gift_id, gift_count);
                  SETNX(idempotent_key, 1);
                  GetGiftInfo(gift_id, &gift_info);
                  BatchQueryGiftInfo(gift_ids, &gift_infos);
                  GetOffNum(coupon_info, gift_price);
                  DecrCouponStock(coupon_id, 1);
                  reward_client.Send(uid, order_id, amount);
                  auto order_id = MakeOrderId(uid, GetNowMs());
                  TranslateEx(uid, text_model, {{"[001]", "campName"}}, out);
                  SendBroadcastMessage(room_id, uid, msg);
                  reportUserChatEvent(uid, room_id, ret);
                  TriggerRoomEvent(room_id, event);
                  JoinGroupMediaRoom(uid, room_id);
                  SetRoomTypeFlag(room_id, flags);
                  InviteGroupMic(room_owner_uid, target_uid, mic_id);
                  checkAndCleanDirtyMicInfo(uid, mic_id);
                  BuildRoomList(req, res);
                  addedUids.insert(room_uid);
                  PkInvite(from_room_id, to_room_id, session_id);
                  getPkServiceMaster(room_id);
                  InsertRobotTask(room_id, task_id);
                  reportActionToHive(robot_task);
                  RoomCommonReport(room_id, uid, action);
                  GetRoomInfoFromMemCache(room_id, &room_info);
                }
                '''
            ),
            encoding="utf-8",
        )

    def test_business_cpp_rules_match_domain_samples(self):
        proc = subprocess.run(
            [
                "sudo",
                "-n",
                "docker",
                "exec",
                "-w",
                CONTAINER_WORKSPACE,
                AST_CHECKER_CONTAINER,
                "ast-grep",
                "scan",
                "--config",
                "sgconfig.yml",
                "--json=stream",
                "--threads",
                "1",
                "sample.cpp",
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rule_ids = {
            json.loads(line)["ruleId"]
            for line in proc.stdout.splitlines()
            if line.strip()
        }

        expected = {
            "cpp.basis.basis_common.review",
            "cpp.basis.user_profile.review",
            "cpp.gift.cache_consistency.review",
            "cpp.gift.function_param_semantic.review",
            "cpp.gift.gift_config.review",
            "cpp.gift.gift_coupons.review",
            "cpp.gift.gift_query.review",
            "cpp.gift.gift_send.review",
            "cpp.revenue.reward_issuance.review",
            "cpp.revenue.variable_literal_confusion.review",
            "cpp.room.broadcast.review",
            "cpp.room.event_trigger.review",
            "cpp.room.group_media.review",
            "cpp.room.group_mic.review",
            "cpp.room.list.review",
            "cpp.room.pk.review",
            "cpp.room.robot.review",
            "cpp.room.room_common.review",
            "cpp.room.room_info.review",
        }
        self.assertTrue(expected.issubset(rule_ids), sorted(expected - rule_ids))


if __name__ == "__main__":
    unittest.main()
