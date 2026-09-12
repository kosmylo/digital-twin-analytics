from .serializers import MyTokenObtainPairSerializer, MyRefreshTokenSerializer
from rest_framework.permissions import AllowAny, IsAdminUser, IsAuthenticated
from django.conf import settings
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework.response import Response
from rest_framework import status, viewsets
from .serializers import RegisterSerializer, UserSerializer
from rest_framework import generics
from rest_framework.generics import GenericAPIView
from rest_framework.mixins import UpdateModelMixin

from django.contrib.auth import get_user_model
CustomUser = get_user_model()


class MyRefreshTokenView(TokenRefreshView):
    """
    MyRefreshTokenView allows anyone to get back an access token by providing a refresh 
    token in the request body
    """
    serializer_class = MyRefreshTokenSerializer


class MyObtainTokenPairView(TokenObtainPairView):
    '''
    The MyObtainTokenPairView is set to allow any to make a request to login.
    The request should look like:
    {
        "username":"example-username",
        "password":"example-password"
    }
    If the user exists in the database,
    then a token will be returned for authentication.
    '''
    permission_classes = (AllowAny,)
    serializer_class = MyTokenObtainPairSerializer


class RegisterView(generics.CreateAPIView):
    '''
    The RegisterView is set to allow any to make a request to register.
    The request should look like:
    {
        "username":"example-username",
        "password":"example-password",
        "password_confirmation":"example-password",
        "email":"example@email.com",
        "first_name":"Example",
        "last_name":"Name",
        "role:"Operator"
    }
    If the user doesn't exist in the database (email and username),
    then one will be created
    '''
    queryset = CustomUser.objects.all()
    # Accounts carry privileged roles (Operator, Developer), so provisioning is
    # administrator-controlled by default. ALLOW_PUBLIC_REGISTRATION=1 opens this
    # endpoint for an isolated local installation only.
    permission_classes = (AllowAny,) if getattr(settings, "ALLOW_PUBLIC_REGISTRATION", False) else (IsAdminUser,)
    serializer_class = RegisterSerializer


class LogoutView(APIView):
    '''
    LogoutView sends the token into a blacklist in order to invalidate it
    for future requests.
    A backend safety precaution to unauthenticate the specific user.
    The request should look like:
    {
        "refresh":"refresh-token-here",
    }
    And should be sent with the access token as an authorization bearer token.
    '''
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        try:
            refresh_token = request.data["refresh"]
            token = RefreshToken(refresh_token)
            token.blacklist()
            return Response("Successful Logout",
                            status=status.HTTP_205_RESET_CONTENT)
        except Exception as e:
            return Response(status=status.HTTP_400_BAD_REQUEST)


class UserViewSet(viewsets.ModelViewSet):
    '''
    User information to get the list of all users
    or to get a single user
    '''
    queryset = CustomUser.objects.all()
    serializer_class = UserSerializer
    permission_classes = (IsAdminUser,)   # account listing and editing are administrator functions


class UserPartialUpdateView(GenericAPIView, UpdateModelMixin):
    '''
    You just need to provide the field which is to be modified in the JSON
    for example a request body can look like this:
    {
        "key":"value"
    }
    '''
    queryset = CustomUser.objects.all()
    serializer_class = UserSerializer
    permission_classes = (IsAdminUser,)   # account listing and editing are administrator functions

    def patch(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)
