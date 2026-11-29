### in app.py
from oneberth import Component 

def new_todo_webapp():
    todo_app = Component(...)
    return todo_app



### in main.py

from oneberth import single_app


todo_component = new_todo_webapp()

todo_app = single_app(todo_app) 

