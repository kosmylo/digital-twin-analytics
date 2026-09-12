from django.urls import path
from authentication.views import (
    LogoutView, RegisterView,
    MyObtainTokenPairView,
    MyRefreshTokenView,
    UserViewSet,
    UserPartialUpdateView,
)
from rest_framework.urlpatterns import format_suffix_patterns

'''
The below variables are so we can use the ViewSets in the url patterns
'''
user_detail = UserViewSet.as_view({
    'get': 'retrieve'
})

user_list = UserViewSet.as_view({
    'get': 'list'
})


'''
url patterns are for the endpoint to make requests to the server
'''
urlpatterns = format_suffix_patterns([
    path('login/', MyObtainTokenPairView.as_view(), name='token_obtain_pair'),
    path('refresh/', MyRefreshTokenView.as_view(), name='token_refresh'),
    path('register/', RegisterView.as_view(), name='authentication_register'),
    path('logout/', LogoutView.as_view(), name='authentication_logout'),
    path('users/', user_list, name='authentication_users'),
    path('users/update/<int:pk>/',
         UserPartialUpdateView.as_view(), name="user_update"),
    path('users/<int:pk>/', user_detail, name='authentication-user')
])
