# views.py
from django.utils import timezone
import json
import math
import os
#from ollama import chat
from rest_framework import viewsets, permissions, generics, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAdminUser
from rest_framework.views import APIView
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.http import StreamingHttpResponse
from django.contrib.auth.models import User
from rest_framework.decorators import authentication_classes

from rest_framework_simplejwt.tokens import RefreshToken
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter
from allauth.socialaccount.providers.oauth2.client import OAuth2Client
from dj_rest_auth.registration.views import SocialLoginView


from .models import (
    OrgNode, Tharipistneeded, UserHomepageDB, 
    UserChatDB, TeamData, UserConsent, UserDrillDown, UserDashboard, UserFeedback, 
    #UserChatSummary,UserPsycoData,UserPsycoDataHistory,UserPersonalityDataHistoric,UserPersonalityData
    UserPsycoProcessedData,UserPsycoProcessedDataHistory
)

from .serializers import (
    RegisterSerializer, TherapistNeededSerializer, UserConsentSerializer, HomePageSerializer, ChatSerializer, 
    OrgNodeSerializer, UserFeedbackSerializer, 
    TeamDataSerializer, UserDrillDownSerializer, UserDashboardSerializer,UserPsycoDataSerializer,
    #UserPsycoDataHistorySerializer,UserPersonalityDataSerializer,UserPersonalityDataHistoricSerializer,
    UserPsycoProcessedDataSerializer,UserPsycoProcessedDataHistorySerializer
)
from .Ai import AIServiceError, therpy_ai_response, consiler_ai_responce, summarize_chat_history
from .permissions import IsHierarchicalSuperior
from .tasks import generate_drill_down_lists

class ChatViewSet(viewsets.ModelViewSet):
    serializer_class = ChatSerializer
    permission_classes = [permissions.IsAuthenticated]

    # The newest turns of a conversation are sent to the model as they are,
    # everything older is summarised.  Both parts are bounded, so a long
    # conversation cannot blow up the request.
    RECENT_TOKEN_BUDGET = 2000

    def get_queryset(self):
        chat_id = self.request.query_params.get('chat_id')
        if chat_id is None:
             return UserChatDB.objects.none()
        
        chat_session = get_object_or_404(UserHomepageDB, id=chat_id, owner=self.request.user)
        return UserChatDB.objects.filter(chat=chat_session, owner=self.request.user)

    @action(detail=False, methods=['post'])
    def continue_chat(self, request):
        user_prompt = request.data.get('prompt')
        ai_mode = request.data.get('mode')
        chat_id = request.data.get('ChatID')
    
        if not user_prompt or not chat_id:
            return Response({'error': 'Prompt and ChatID are required'}, status=400)
    
        chat_session = get_object_or_404(UserHomepageDB, id=chat_id, owner=request.user)
        history_obj = get_object_or_404(UserChatDB, chat=chat_session, owner=request.user)
        current_history = history_obj.content if isinstance(history_obj.content, list) else []
        
        # Context Window Logic: the newest turns are kept as they are, the
        # older ones are summarised.  The summary is flattened into the
        # window, a nested summary is not a valid turn.
        recent = []
        total_words = 0
        cut = len(current_history)
        for index in range(len(current_history) - 1, -1, -1):
            chat = current_history[index]
            if not isinstance(chat, dict):
                # A malformed turn is skipped, it must not shift the border
                # between the summarised and the kept turns.
                continue
            msg_content = chat.get("content") or chat.get("message") or ""
            words = len(msg_content.split())
            # The newest turn is always kept, even when it alone is bigger
            # than the budget.
            if recent and math.ceil((total_words + words) * 1.5) > self.RECENT_TOKEN_BUDGET:
                break
            recent.append(chat)
            total_words += words
            cut = index
        recent.reverse()

        older = current_history[:cut]
        context_window = list(recent)

        to_summarise = []
        for chat in older:
            if not isinstance(chat, dict):
                continue
            normalised = chat.copy()
            normalised["content"] = chat.get("content") or chat.get("message") or ""
            to_summarise.append(normalised)

        if to_summarise:
            try:
                get_chat_summary = summarize_chat_history(to_summarise)
            except AIServiceError as exc:
                return Response(
                    {"error": f"Could not summarise the conversation: {exc}"},
                    status=503,
                )
            context_window = list(get_chat_summary) + list(recent)

        def stream_wrapper():
            full_reply = ""
            try:    
                if ai_mode == "therapy":
                    gen = therpy_ai_response(user_prompt, context_window, request.user.username)
                else:
                    gen = consiler_ai_responce(user_prompt, context_window, request.user.username)

                for token in gen:
                    full_reply += token
                    yield token
                
                current_history.append({
                    "role": "user", 
                    "content": user_prompt,
                    "message": user_prompt 
                })
                current_history.append({
                    "role": "assistant", 
                    "content": full_reply,
                    "message": full_reply
                })
                
                history_obj.content = current_history
                history_obj.to_be_summarized = True
                history_obj.save()

            except Exception as e:
                # The answer is streamed, so the status code is already sent.
                # The failure is reported in the stream itself and nothing is
                # stored: an empty answer must not look like a reply.
                yield f"\n[Error: {str(e)}]"

        return StreamingHttpResponse(stream_wrapper(), headers={'Content-Type': 'text/plain'})

    @action(detail=False, methods=['delete'])
    def delete_chat(self, request):
        chat_id = request.data.get('ChatID')
        chat_session = get_object_or_404(UserHomepageDB, id=chat_id, owner=request.user)
        history_obj = get_object_or_404(UserChatDB, chat=chat_session, owner=request.user)
        
        history_obj.content = []
        history_obj.save()
        return Response({'status': 'Chat history cleared'})

class OldChatsViewSet(viewsets.ModelViewSet):
    serializer_class = HomePageSerializer 
    permission_classes = [permissions.IsAuthenticated] 

    def get_queryset(self):
        return UserHomepageDB.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        session = serializer.save(owner=self.request.user)
        UserChatDB.objects.create(
            owner=self.request.user, 
            chat=session, 
            content=[],
            to_be_summarized=False,
        )

class UserDrillDownViewSet(viewsets.ModelViewSet):
    serializer_class = UserDrillDownSerializer
    permission_classes = [permissions.IsAuthenticated]
    def get_queryset(self):
        return UserDrillDown.objects.filter(owner=self.request.user)

class UserDashboardViewSet(viewsets.ModelViewSet):
    serializer_class = UserDashboardSerializer
    permission_classes = [permissions.IsAuthenticated]
    def get_queryset(self):
        return UserDashboard.objects.filter(owner=self.request.user)

class UserFeedbackViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = UserFeedbackSerializer

    def get_queryset(self):
        return UserFeedback.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)

class UserConsentViewSet(viewsets.ModelViewSet):
    queryset = UserConsent.objects.all()
    serializer_class = UserConsentSerializer
    permission_classes = [AllowAny]

    def get_queryset(self):
        # A consent record carries the IP address and the user agent, so it is
        # only ever listed for the user it belongs to.
        if not self.request.user.is_authenticated:
            return UserConsent.objects.none()
        return UserConsent.objects.filter(user=self.request.user)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        response = Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

        response.set_cookie(
            key='consent_version_held',
            value=serializer.data.get('consent_version', 'v1.0-2026'),
            max_age=31536000, 
            httponly=False,   
            samesite='None',  
            secure=True       
        )

        return response

    def perform_create(self, serializer):
        serializer.save(
            user_agent=self.request.META.get('HTTP_USER_AGENT', ''),
            user=self.request.user if self.request.user.is_authenticated else None
        )

    @action(detail=False, methods=['get']) 
    @authentication_classes([]) 
    def needs_new_consent(self, request):
        CURRENT_VERSION = "v1.0-2026" 

        user_held_version = request.COOKIES.get('consent_version_held')
        # v need to make sure frontend saves cookie even after session or just bring this data to bd 
        #print(f"DEBUG: Cookie received from frontend: {user_held_version}")
        needs_consent = user_held_version != CURRENT_VERSION

        return Response({'needs_consent': needs_consent})


class OrgNodeViewSet(viewsets.ModelViewSet):
    serializer_class = OrgNodeSerializer
    permission_classes = [IsAuthenticated, IsHierarchicalSuperior]

    def get_queryset(self):
        """Only the nodes of the requester's own subtree are visible."""
        user = self.request.user
        if user.is_superuser:
            return OrgNode.objects.all()
        node = getattr(user, "org_node", None)
        if node is None:
            return OrgNode.objects.none()
        node_ids = [node.id] + sorted(IsHierarchicalSuperior.descendant_ids(node.id))
        return OrgNode.objects.filter(id__in=node_ids)

    def perform_create(self, serializer):
        # The organisation chart is administered: a normal user may not add
        # nodes to it.
        if not self.request.user.is_superuser:
            raise PermissionDenied(
                "only an administrator can change the organisation chart"
            )
        serializer.save()

    def perform_update(self, serializer):
        if not self.request.user.is_superuser:
            raise PermissionDenied(
                "only an administrator can change the organisation chart"
            )
        serializer.save()

    def perform_destroy(self, instance):
        if not self.request.user.is_superuser:
            raise PermissionDenied(
                "only an administrator can change the organisation chart"
            )
        instance.delete()

    @action(detail=True, methods=['get'])
    def health_dashboard(self, request, pk=None):
        target_node = self.get_object() 
        #requester_node = request.user.org_node

        try:
            dashboard = TeamData.objects.get(node=target_node)# this is to see his own team's performance data, not the subordinates data. The subordinate data is in the TeamData model and is accessed in the 'else' block below.
            
            serializer = TeamDataSerializer(dashboard)##
            return Response(serializer.data)
            
        except TeamData.DoesNotExist:
            return Response({"data": ["error", "No dashboard data available yet. Wait for midnight processing."]}, status=404)
       
    @action(detail=True, methods=['post'], permission_classes=[IsAdminUser])
    def replace_employee(self, request, pk=None):
        """
        Logic:
        - 'pk' is the OLD person (leaving).
        - 'replacement_id' is the NEW person (taking the seat).
        """
        old_node_id = pk
        new_node_id = request.data.get('replacement') 

        if not new_node_id:
            return Response({"error": "replacement ID is required"}, status=400)

        try:
            with transaction.atomic():
                
                old_node = OrgNode.objects.get(pk=old_node_id)
                new_node = OrgNode.objects.get(pk=new_node_id)

                if old_node.company != new_node.company:
                    return Response({"error": "Cannot cross-promote between companies"}, status=400)

                new_node.structure_level = old_node.structure_level
                
                new_node.parent = old_node.parent 
                
                new_node.save()

                old_node.children.exclude(id=new_node.id).update(parent=new_node)

                old_node.delete()
                generate_drill_down_lists(new_node)
                return Response({
                    "message": f"Success. {new_node.user.username} has replaced {old_node.user.username}."
                })

        except OrgNode.DoesNotExist:
            return Response({"error": "Node not found"}, status=404)
        except Exception as e:
            return Response({"error": str(e)}, status=500)

# for jwt token auth and registration
class RegisterView(generics.CreateAPIView):
    queryset = User.objects.all()
    permission_classes = (AllowAny,)
    serializer_class = RegisterSerializer



class GoogleLogin(SocialLoginView):
    adapter_class = GoogleOAuth2Adapter
    client_class = OAuth2Client

    def post(self, request, *args, **kwargs):
        if request.data.get('id_token') and not request.data.get('access_token'):
            if isinstance(request.data, dict):
                request.data['access_token'] = request.data['id_token']
            else:
                data = request.data.copy()
                data['access_token'] = data['id_token']
                request._full_data = data
                
        response = super().post(request, *args, **kwargs)

        if response.status_code == 200:
            user = self.user 
            
            refresh = RefreshToken.for_user(user)
            response.data['access'] = str(refresh.access_token)
            response.data['refresh'] = str(refresh)
            
        return response
    
class TherapistNeededView(viewsets.ModelViewSet):
    serializer_class = TherapistNeededSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """The escalation records of the requester and of their team.

        A record says that a person needs a real therapist, so a user only
        sees their own record and a manager the records of their own subtree.
        """
        user = self.request.user
        node = getattr(user, "org_node", None)
        if node is None:
            return Tharipistneeded.objects.filter(owner=user)
        node_ids = [node.id] + sorted(IsHierarchicalSuperior.descendant_ids(node.id))
        owners = User.objects.filter(org_node__id__in=node_ids)
        return Tharipistneeded.objects.filter(owner__in=owners)

    def perform_create(self, serializer):
        serializer.save(
            owner=self.request.user, 
            submitted_at=timezone.now(), 
            in_need=True
        )

class UserPsycoProcessedDataViewSet(viewsets.ModelViewSet):
    serializer_class = UserPsycoProcessedDataSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return UserPsycoProcessedData.objects.filter(owner=self.request.user)

class UserPsycoProcessedDataHistoryViewSet(viewsets.ModelViewSet):
    serializer_class = UserPsycoProcessedDataHistorySerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return UserPsycoProcessedDataHistory.objects.filter(owner=self.request.user)

'''
class UserPersonalityDataViewSet(viewsets.ModelViewSet):
    serializer_class = UserPersonalityDataSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return UserPersonalityData.objects.filter(owner=self.request.user)

class UserPersonalityDataHistoricViewSet(viewsets.ModelViewSet):
    serializer_class = UserPersonalityDataHistoricSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return UserPersonalityDataHistoric.objects.filter(owner=self.request.user)
'''