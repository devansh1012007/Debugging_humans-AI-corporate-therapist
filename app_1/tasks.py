# app_1/tasks.py
from datetime import date
from .models import ( OrgNode, UserChatSummary, UserDashboard, UserDashboard,
                    User, UserChatDB, UserDrillDown, TeamData, TeamDataHistory,
                    UserDashboardHistory,UserPersonalityData,UserPsycoData,
                    UserPsycoDataHistory,UserPersonalityDataHistoric,
                    UserPsycoProcessedDataHistory,UserPsycoProcessedData,
                    Tharipistneeded,
)
from .problems_AI import DashboardError, TeamDashboard_data, UserDashboard_data
from .Ai import AIServiceError, personality_extractor, summarize_chat_history,assesment
from .assessment import run_assessment
import math
import json
import dataclasses
def generate_drill_down_lists(target):
   
    subordinates = target.children.all()
    
    if target.user is None:
        # A vacant node has nobody to own the drill down list.
        return []

    drill_down_list, created = UserDrillDown.objects.get_or_create(
        owner=target.user,
        defaults={'content': []}
    )

    new_drill_down = []
    
    new_drill_down.append({
        "node_id": target.id,
        "name": target.name,
        "title": target.structure_level.name if target.structure_level else "No Title",
        "has_team": subordinates.exists() 
    })

    for child in subordinates:
        new_drill_down.append({
            "node_id": child.id,
            "name": child.name,
            "title": child.structure_level.name if child.structure_level else "No Title",
            "has_team": child.children.exists() 
        })

    drill_down_list.content = new_drill_down
    drill_down_list.save()
    
    return new_drill_down

def my_daily_function():
    #mid_night() # this will be uncomented in future
    #get_report()
    process_midnight_snapshots()


# The four sections of the mental health assessment.  The AI service only
# reports the fields that changed, so a full snapshot is rebuilt from the
# stored baseline before it can be scored.
ASSESSMENT_SECTIONS = ("Personality", "Burnout", "Depression", "Anxiety")

# The answers the assessment is scored with.
ASSESSMENT_ANSWERS = ("Disagree", "Neutral", "Agree")


def merge_assessment(baseline, update):
    """Merge a partial assessment update into the stored baseline.

    The assessment endpoint returns only the fields that changed, together
    with the meta keys ``No Change``, ``confidence`` and
    ``raise_to_real_therapist``.  Merging keeps the stored baseline complete,
    so the next run still has a full picture to work from.

    Only the answers the scorer understands are merged in: a malformed answer
    would otherwise poison the baseline and break every later run.  A model
    may answer with the bare answer or with an object that carries the answer
    and a per field confidence, both are understood.
    """
    merged = {}
    for section in ASSESSMENT_SECTIONS:
        stored = baseline.get(section) if isinstance(baseline, dict) else None
        merged[section] = dict(stored) if isinstance(stored, dict) else {}

    if isinstance(update, dict):
        for section in ASSESSMENT_SECTIONS:
            changes = update.get(section)
            if not isinstance(changes, dict):
                continue
            for question, answer in changes.items():
                normalised = _normalise_assessment_answer(answer)
                if normalised is None:
                    print(
                        f"[get_report] ignored the unusable answer for {question!r} "
                        f"in {section}: {answer!r}"
                    )
                    continue
                merged[section][question] = normalised

    return merged


def _normalise_assessment_answer(answer):
    """Return the answer the scorer understands, or ``None``.

    The assessment prompt asks for the answer of every changed field, so the
    answer is normally a bare string.  A model may also wrap it in an object
    together with a confidence, that shape is unwrapped here.  Anything else
    is rejected, so a malformed answer cannot poison the baseline.
    """
    if isinstance(answer, dict):
        answer = answer.get("answer", answer.get("value"))
    if not isinstance(answer, str):
        return None
    answer = answer.strip().capitalize()
    if answer in ASSESSMENT_ANSWERS:
        return answer
    return None


def get_direct_reports_ids(root_id, include_self=True):
    children_ids = list(OrgNode.objects.filter(parent_id=root_id).values_list('id', flat=True))
    
    if include_self:
        children_ids.append(root_id)
        
    return children_ids



def mid_night():
    """Summarise the chats that are marked for summarisation.

    Every chat turn sets ``to_be_summarized``, this job turns those chats
    into a stored summary and clears the flag again.
    """
    for history_obj in UserChatDB.objects.filter(to_be_summarized=True):
        try:
            summary = summarize_chat_history(history_obj.content)
        except AIServiceError as exc:
            print(f"[mid_night] summarisation failed for chat {history_obj.id}: {exc}")
            continue

        UserChatSummary.objects.update_or_create(
            owner=history_obj.owner,
            chat=history_obj.chat,
            defaults={'content': summary},
        )
        history_obj.to_be_summarized = False
        history_obj.save()

def _collect_chat_chunks(user, token_budget=5000):
    """Collect the chats of a user into chunks of about ``token_budget`` tokens.

    Everything but the last chunk is summarised by the AI service.  When the
    summariser is unavailable ``None`` is returned: the caller then skips the
    user instead of handing the raw, unbounded conversation to the model.
    """
    chunks = []
    chats = []
    total_words = 0

    for chat in UserChatDB.objects.filter(owner=user):
        for item in chat.content or []:
            if not isinstance(item, dict):
                # A malformed turn must not stop the whole run.
                continue
            message = item.get("message", "") or ""
            total_words += len(message.split())
            estimated_tokens = math.ceil(total_words * 1.5)
            chats.append(item)
            if estimated_tokens > token_budget:
                try:
                    chunks.append(summarize_chat_history(chats))
                except AIServiceError as exc:
                    print(f"[get_report] summarisation failed for {user}: {exc}")
                    return None
                chats = []
                total_words = 0

    chunks.append(chats)
    return chunks


def _assess_user(user):
    """Score the assessment of a single user and store the result."""
    User_data, created = UserPsycoData.objects.get_or_create(
        owner=user,
        defaults={'content': {
    "Personality": {
      "Does the user tend not to worry excessively?": "Neutral",
      "Does the user generally like most people they meet?": "Neutral",
      "Does the user have a very active imagination?": "Neutral",
      "Is the user known for prudence and common sense?": "Neutral",
      "Does the user often get angry about how people treat them?": "Neutral",
      "Does the user shy away from crowds of people?": "Neutral",
      "Are aesthetic and artistic concerns relatively unimportant to the user?": "Neutral",
      "Is the user not crafty or sly by nature?": "Neutral",
      "Does the user prefer keeping options open rather than planning everything in advance?": "Neutral",
      "Does the user rarely feel lonely or sad?": "Neutral",
      "Is the user dominant, forceful, and assertive?": "Neutral",
      "Does the user feel life would be uninteresting without strong emotions?": "Neutral",
      "Do some people perceive the user as selfish or egotistical?": "Neutral",
      "Does the user try to perform all assigned tasks conscientiously?": "Neutral",
      "Does the user dread making social blunders when interacting with others?": "Neutral",
      "Does the user have a leisurely style in work and play?": "Neutral",
      "Is the user fairly set in their ways?": "Neutral",
      "Does the user prefer cooperating with others rather than competing?": "Neutral",
      "Is the user easy-going and somewhat lackadaisical?": "Neutral",
      "Does the user rarely overindulge in anything?": "Neutral",
      "Does the user often crave excitement?": "Neutral",
      "Does the user enjoy playing with theories or abstract ideas?": "Neutral",
      "Does the user not mind bragging about talents and accomplishments?": "Neutral",
      "Is the user good at pacing themselves to complete tasks on time?": "Neutral",
      "Does the user often feel helpless and want others to solve their problems?": "Neutral",
      "Has the user never literally jumped for joy?": "Neutral",
      "Is the user often the life of the party?": "Neutral",
      "Does the user feel little concern for others?": "Neutral",
      "Is the user always prepared?": "Neutral",
      "Does the user get stressed out easily?": "Neutral",
      "Does the user have a rich vocabulary?": "Neutral",
      "Does the user tend not to talk much?": "Neutral",
      "Is the user interested in people?": "Neutral",
      "Does the user leave their belongings around?": "Neutral",
      "Is the user relaxed most of the time?": "Neutral",
      "Does the user have difficulty understanding abstract ideas?": "Neutral",
      "Does the user feel comfortable around people?": "Neutral",
      "Does the user insult people?": "Neutral",
      "Does the user pay attention to details?": "Neutral",
      "Does the user worry about things?": "Neutral",
      "Does the user have a vivid imagination?": "Neutral",
      "Does the user prefer to keep in the background?": "Neutral",
      "Is the user generally uninterested in others?": "Neutral",
      "Does the user like order?": "Neutral",
      "Is the user quiet around strangers?": "Neutral",
      "Does the user make people feel at ease?": "Neutral",
      "Is the user exacting or precise in their work?": "Neutral",
      "Does the user often feel sad or blue?": "Neutral",
      "Is the user full of ideas?": "Neutral"
    },
    "Burnout": {
      "Does the user feel emotionally exhausted because of their work?": "Neutral",
      "Does the user feel worn out at the end of a working day?": "Neutral",
      "Does the user feel tired upon waking and facing a new workday?": "Neutral",
      "Can the user easily understand the actions of colleagues or supervisors?": "Neutral",
      "Does the user feel they treat some colleagues impersonally, like objects?": "Neutral",
      "Does the user find working with people all day stressful?": "Neutral",
      "Is the user afraid their work is making them emotionally harder?": "Neutral",
      "Does the user feel full of energy?": "Neutral",
      "Does the user feel frustrated by their work?": "Neutral",
      "Does the user feel they work too hard?": "Neutral",
      "Is the user uninterested in what is going on with many colleagues?": "Neutral",
      "Does the user find direct contact with people at work too stressful?": "Neutral",
      "Does the user find it easy to create a relaxed work atmosphere?": "Neutral",
      "Does the user feel stimulated after working closely with colleagues?": "Neutral",
      "Has the user achieved many rewarding work objectives?": "Neutral",
      "Is the user relaxed when dealing with emotional problems at work?": "Neutral",
      "Does the user feel colleagues blame them for their problems?": "Neutral"
    },
    "Depression": {
      "Does the user experience a depressed mood such as sadness or hopelessness?": "Neutral",
      "Does the user experience feelings of guilt?": "Neutral",
      "Does the user experience suicidal thoughts or behaviors?": "Neutral",
      "Does the user have difficulty falling asleep?": "Neutral",
      "Does the user experience disturbed sleep during the night?": "Neutral",
      "Does the user wake up early due to sleep disturbance?": "Neutral",
      "Has the user's interest in work or activities decreased?": "Neutral",
      "Does the user show psychomotor slowing?": "Neutral",
      "Does the user experience agitation or restlessness?": "Neutral",
      "Does the user experience psychological anxiety?": "Neutral",
      "Does the user experience physical anxiety symptoms?": "Neutral",
      "Does the user experience gastrointestinal symptoms?": "Neutral",
      "Does the user experience general physical symptoms?": "Neutral",
      "Does the user experience sexual or genital symptoms?": "Neutral",
      "Does the user show excessive concern about health?": "Neutral"
    },
    "Anxiety": {
      "Does the user experience an anxious mood?": "Neutral",
      "Does the user experience tension or nervousness?": "Neutral",
      "Does the user experience fears?": "Neutral",
      "Does the user experience insomnia related to anxiety?": "Neutral",
      "Does the user have difficulty concentrating due to anxiety?": "Neutral",
      "Does the user experience depressed mood related to anxiety?": "Neutral",
      "Does the user experience muscular symptoms?": "Neutral",
      "Does the user experience sensory symptoms?": "Neutral",
      "Does the user experience cardiovascular symptoms?": "Neutral",
      "Does the user experience respiratory symptoms?": "Neutral",
      "Does the user experience gastrointestinal symptoms related to anxiety?": "Neutral",
      "Does the user experience genitourinary symptoms related to anxiety?": "Neutral",
      "Does the user experience autonomic symptoms?": "Neutral"
    }}}  
          )
    
    old_data_list = User_data.content if isinstance(User_data.content, dict) else {}
    b = _collect_chat_chunks(user)
    if b is None:
        # The summariser is unavailable.  The raw, unbounded conversation is
        # not handed to the model instead, this user is skipped for this run.
        return
    try:
        AI_data = assesment(old_data_list,b)
    except AIServiceError as exc:
        print(f"[get_report] assessment failed for {user}: {exc}")
        return

    if isinstance(AI_data, str):
        try:
            AI_data = json.loads(AI_data)
        except ValueError:
            AI_data = None

    if not isinstance(AI_data, dict):
        print(
            f"[get_report] the assessment for {user} is not a JSON object "
            f"({type(AI_data).__name__}) - skipped"
        )
        return

    # The assessment endpoint only reports the fields that changed, so the
    # update is merged into the stored baseline before it is scored.
    merged_assessment = merge_assessment(old_data_list, AI_data)

    processed_data = {"content": merged_assessment,
                      "date": str(date.today())}
    if "raise_to_real_therapist" in AI_data:
        processed_data["raise_to_real_therapist"] = AI_data["raise_to_real_therapist"]
        if AI_data["raise_to_real_therapist"]:
            # The escalation has to end up where a manager can see it, not
            # only in the stored history.
            if not Tharipistneeded.objects.filter(owner=user, in_need=True).exists():
                Tharipistneeded.objects.create(owner=user, in_need=True)

    # data processing
    try:
        result = run_assessment(merged_assessment)
    except Exception as exc:
        print(f"[get_report] scoring failed for {user}: {exc}")
        return

    # The baseline and the history are only written once the assessment
    # could be scored.
    history_doc, created = UserPsycoDataHistory.objects.get_or_create(
        owner=user,
        defaults={'content': []}
    )
    User_data.content = merged_assessment
    User_data.save()
    history_list = history_doc.content if isinstance(history_doc.content, list) else []
    history_list.append(processed_data)
    history_doc.content = history_list
    history_doc.save()

    processed_data = {"content":json.dumps(dataclasses.asdict(result), indent=2),# double content layer
                      "date": str(date.today())}
    processed_user_data ,created = UserPsycoProcessedData.objects.get_or_create(
        owner=user,
        defaults={'content': []}
    )
    history_doc, created = UserPsycoProcessedDataHistory.objects.get_or_create(
        owner=user,
        defaults={'content': []}
    )
    #old_data_list = processed_user_data.content if isinstance(processed_user_data.content, dict) else None
    processed_user_data.content = json.dumps(dataclasses.asdict(result), indent=2)
    processed_user_data.save()
    history_list = history_doc.content if isinstance(history_doc.content, list) else []
    history_list.append(processed_data)
    history_doc.content = history_list
    history_doc.save()


def _update_user_personality(user):
    """Merge the new chat evidence into the stored personality profile."""
    User_data, created = UserPersonalityData.objects.get_or_create(
        owner=user,
        defaults={'content': {}})# it does not cause error that key of json should be in double quotes 
    old_data_list = User_data.content if isinstance(User_data.content, dict) else None
    b = _collect_chat_chunks(user)
    if b is None:
        # The summariser is unavailable.  The raw, unbounded conversation is
        # not handed to the model instead, this user is skipped for this run.
        return
    try:
        # The personality profile has its own endpoint: it merges the new
        # evidence into the stored profile instead of returning an
        # assessment.
        AI_data = personality_extractor(b, old_data_list or {})
    except AIServiceError as exc:
        print(f"[get_report] personality extraction failed for {user}: {exc}")
        return
    if not isinstance(AI_data, dict):
        print(
            f"[get_report] the personality profile for {user} is not a JSON object "
            f"({type(AI_data).__name__}) - skipped"
        )
        return
    processed_data = {"content": AI_data, "date": str(date.today())}
    history_doc, created = UserPersonalityDataHistoric.objects.get_or_create(
        owner=user,
        defaults={'content': []}
    )
    old_data_list = processed_data["content"]
    User_data.content = old_data_list
    User_data.save()
    history_list = history_doc.content if isinstance(history_doc.content, list) else []
    history_list.append(processed_data)
    history_doc.content = history_list
    history_doc.save()


def get_report():
    """Run the assessment and the personality extraction for every user.

    A user that cannot be processed is skipped: one broken user must never
    abort the run for everybody else.
    """
    for user in User.objects.all():
        try:
            _assess_user(user)
        except Exception as exc:
            print(f"[get_report] the assessment of {user} failed: {exc}")

    for user in User.objects.all():
        try:
            _update_user_personality(user)
        except Exception as exc:
            print(f"[get_report] the personality profile of {user} failed: {exc}")


###############################################################33


def process_midnight_snapshots():
    """Build the personal and the team dashboards of every user.

    A user that cannot be processed is skipped: one broken user must never
    abort the run for everybody else.
    """
    users = User.objects.all()

    for user in users:
        try:
            _snapshot_user(user)
        except Exception as exc:
            print(f"[midnight] the snapshot of {user} failed: {exc}")

    _snapshot_team_dashboards(users)


def _snapshot_user(user):
    """Build the personal dashboard of a single user."""
    chats = []
    personal_doc, created = UserDashboard.objects.get_or_create(
        owner=user,
        defaults={'content': []}
    )
    user_chats = UserChatDB.objects.filter(owner=user)
    Personal_list = personal_doc.content if isinstance(personal_doc.content, list) else []
    
    processed_data = {
        "content": Personal_list
    }
    
    DashBoardDataAI = None
    total_words = 0
    dashboard_failed = False

    for chat in user_chats:
        for item in chat.content or []:
            if not isinstance(item, dict):
                # A malformed turn must not stop the whole run.
                continue
            c = item.get("message", "")
            words = c.split()
            total_words += len(words)
            estimated_tokens = math.ceil(total_words * 1.5)
            chats.append(item)

            if estimated_tokens > 30000:
                try:
                    DashBoardDataAI = UserDashboard_data(chats, processed_data)
                except DashboardError as exc:
                    print(f"[midnight] dashboard failed for {user}: {exc}")
                    dashboard_failed = True
                else:
                    processed_data = {
                        "content": DashBoardDataAI.model_dump()
                    }
                    dashboard_failed = False
                total_words = 0
                chats = []

    if chats:
        try:
            DashBoardDataAI = UserDashboard_data(chats, processed_data)
        except DashboardError as exc:
            print(f"[midnight] dashboard failed for {user}: {exc}")
            dashboard_failed = True
        else:
            processed_data = {
                "content": DashBoardDataAI.model_dump()
            }
            dashboard_failed = False

    if dashboard_failed:
        # Nothing new was produced, so neither the history nor the
        # dashboard is touched: a failed run must not look like an empty
        # snapshot.
        return

    history_doc, created = UserDashboardHistory.objects.get_or_create(
        owner=user,
        defaults={'content': []}
    )
    
    history_list = history_doc.content if isinstance(history_doc.content, list) else []
    history_list.append(processed_data)
    history_doc.content = history_list
    history_doc.save()
    
    
    personal_doc.content = [processed_data] 
    personal_doc.save()


def _snapshot_team_dashboards(users):
    """Build the team dashboard of every manager."""
    for employee in users:
        try:
            _snapshot_team_dashboard(employee)
        except Exception as exc:
            print(f"[midnight] the team dashboard of {employee} failed: {exc}")


def _snapshot_team_dashboard(employee):
    """Build the team dashboard of a single manager."""
    # Not every user is part of the organisation chart.
    node = getattr(employee, "org_node", None)
    if node is None or not node.children.exists():
        return
    target_group_ids = get_direct_reports_ids(node.id)
    Dahboards = []

    for node_id in target_group_ids:
        report_node = OrgNode.objects.filter(id=node_id).first()
        if report_node is None or report_node.user_id is None:
            continue
        # The content is passed on, not the model instances: the prompt
        # asks for the problems and positives of the team.
        user_DashBoard = UserDashboard.objects.filter(owner=report_node.user)
        Dahboards.append([dashboard.content for dashboard in user_DashBoard])

    # The stored dashboard is the input of the next run, so it is read
    # before the new one is generated.
    master_doc, created = TeamData.objects.get_or_create(
        node=node,
        defaults={'content': []}
    )
    master_list = master_doc.content if isinstance(master_doc.content, list) else []

    try:
        AI_Output = TeamDashboard_data(Dahboards, master_list)
    except DashboardError as exc:
        print(f"[midnight] team dashboard failed for {employee}: {exc}")
        # Nothing was produced, so the dashboard is not touched: a failed run
        # must not look like an empty team dashboard.
        if created:
            master_doc.delete()
        return
    processed_data = {
        "content": AI_Output.model_dump()
    }

    history_doc, created = TeamDataHistory.objects.get_or_create(
        node=node,
        defaults={'content': []}
    )

    history_list = history_doc.content if isinstance(history_doc.content, list) else []
    history_list.append(processed_data)
    history_doc.content = history_list
    history_doc.save()
    master_doc.content = [processed_data]
    master_doc.save()

