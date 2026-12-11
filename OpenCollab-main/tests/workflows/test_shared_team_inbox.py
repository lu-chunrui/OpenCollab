"""Regression for a Tester reply queued behind a Coder handoff."""

import asyncio

from opencollab.adapters.worktree_pool import WorktreePool
from opencollab.application.event_bus import EventBus
from opencollab.application.scheduler import Scheduler
from opencollab.domain.scheduler import SessionControlBlock
from tests.support.inter_agent_test_support import FakeFactory, FakeSession


def test_shared_analyst_sees_a_pass_sent_before_its_first_call():
    async def scenario():
        model_inputs = []

        class Analyst(FakeSession):
            async def run_loop(self):
                latest = self.added[-1]
                model_inputs.append(latest)
                if "Coder handoff" in latest and "PASS for candidate" not in latest:
                    await scheduler.send_message(0, 2, "verify again", "Please retest the candidate.")
                self.state.mark_done()
                return "delivery"

        analyst = Analyst([], "analyst")
        scheduler = Scheduler(
            session_factory=FakeFactory(analyst),
            worktree_pool=WorktreePool(".", use_worktrees=False),
            event_sink=EventBus(),
            roles=("analyst", "coder", "tester"),
            prebuild_team=True,
            seat_budget="shared",
        )
        scheduler.register_lead(analyst)
        analyst.state.mark_done()
        tester = FakeSession([], "tester")
        for aid, session in ((1, FakeSession([], "coder")), (2, tester)):
            session.state.aid = aid
            session.state.mark_done()
            scheduler.table.add(
                SessionControlBlock(aid=aid, parent_aid=0, agent=session.agent, state=session.state)
            )
            scheduler._sessions[aid] = session

        async with scheduler._turn_gate(2):
            assert "queued" in await scheduler.send_message(1, 0, "handoff", "Coder handoff")
            first_driver = scheduler._tasks[0]
            await asyncio.sleep(0)
            assert not first_driver.done()
            assert "queued" in await scheduler.send_message(2, 0, "verdict", "PASS for candidate")
            assert not model_inputs
        scheduler._release_leases(2)

        await first_driver
        while pending := [task for task in scheduler._tasks.values() if not task.done()]:
            await asyncio.gather(*pending)

        assert len(model_inputs) == 1
        assert 'count="2"' in model_inputs[0]
        assert model_inputs[0].index("Coder handoff") < model_inputs[0].index("PASS for candidate")
        assert not tester.added
        assert not scheduler._message_inbox[0]
        assert not analyst.state.pending_user_messages

    asyncio.run(asyncio.wait_for(scenario(), 3))
