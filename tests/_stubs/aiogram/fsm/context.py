from .state import State


class FSMContext:
    def __init__(self):
        self._state = None
        self._data = {}

    async def get_state(self):
        return self._state

    async def set_state(self, state=None):
        self._state = state.state if isinstance(state, State) else state

    async def get_data(self):
        return dict(self._data)

    async def update_data(self, data=None, **kw):
        if data:
            self._data.update(data)
        self._data.update(kw)
        return dict(self._data)

    async def set_data(self, data):
        self._data = dict(data)

    async def clear(self):
        self._state, self._data = None, {}
