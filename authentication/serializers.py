from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.settings import api_settings
from rest_framework import serializers
from rest_framework.validators import UniqueValidator
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth import get_user_model
CustomUser = get_user_model()


class MyRefreshTokenSerializer(serializers.Serializer):
    """
    This serializer is responsible for returning an access token based on a given refresh
    token, after the last one has been enriched with updated custom claims
    """
    refresh = serializers.CharField()

    def validate(self, attrs):
        decoded_payload = token_backend.decode(attrs['refresh'], verify=True)
        uid = decoded_payload['user_id']
        user = CustomUser.objects.get(id=uid)

        refresh = RefreshToken(attrs['refresh'])

        data = {'access': str(refresh.access_token)}

        if api_settings.ROTATE_REFRESH_TOKENS:
            if api_settings.BLACKLIST_AFTER_ROTATION:
                try:
                    # Attempt to blacklist the given refresh token
                    refresh.blacklist()
                except AttributeError:
                    # If blacklist app not installed, `blacklist` method will
                    # not be present
                    pass

            refresh.set_jti()
            refresh.set_exp()

            data['refresh'] = str(refresh)

        return data


class MyTokenObtainPairSerializer(TokenObtainPairSerializer):
    """
    This returns the access and refresh token that authenticates the user
    (login)
    """
    @classmethod
    def get_token(cls, user):

        token = super(MyTokenObtainPairSerializer, cls).get_token(user)

        # Custom claims to save in the token
        # token['id']= user.id
        token['username'] = user.username

        return token


class UserSerializer(serializers.ModelSerializer):
    '''
    Used for all things regarding the user post-registration 
    (such as password changes, username changes,
    role changes, completed survey changes etc.
    )
    '''
    class Meta:
        model = CustomUser
        fields = ('id', 'username', 'email', 'first_name', 'last_name', 'role', 'is_active')
        read_only_fields = ('id',)


class RegisterSerializer(serializers.ModelSerializer):
    """
    Check that the email is indeed an email, is unique,
    the passwords match and are valid,
    and all other user information has been inserted.
    Creates a user and saves to the database with the information.
    """
    email = serializers.EmailField(
        required=True,
        validators=[UniqueValidator(queryset=CustomUser.objects.all())]
    )

    password = serializers.CharField(
        write_only=True, required=True, validators=[validate_password])
    password_confirmation = serializers.CharField(
        write_only=True, required=True)

    class Meta:
        model = CustomUser
        fields = ('id', 'username', 'password', 'password_confirmation',
                  'email', 'first_name', 'last_name', 'role')
        extra_kwargs = {
            'first_name': {'required': True},
            'last_name': {'required': True}
        }

    def validate(self, attrs):
        if attrs['password'] != attrs['password_confirmation']:
            raise serializers.ValidationError(
                {"password": "Password fields didn't match."})

        return attrs

    def create(self, validated_data):
        user = CustomUser.objects.create(
            username=validated_data['username'],
            email=validated_data['email'],
            first_name=validated_data['first_name'],
            last_name=validated_data['last_name'],
            # The requested role is honored only when an administrator provisions
            # the account; a self-registered account (local installations with
            # ALLOW_PUBLIC_REGISTRATION=1) is created with the Operator role.
            role=(validated_data['role'] if (self.context.get('request') is not None
                                              and getattr(self.context['request'].user, 'is_staff', False))
                  else 'Operator')
        )

        user.set_password(validated_data['password'])
        user.save()

        return user
