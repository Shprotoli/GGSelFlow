from asyncio import create_task, Queue, sleep, Task
from typing import Callable

from ggselflow.handlers.chat_handler import Handler

MAX_SIZE = 50


class EventLoop:
    def __init__(
            self,
            delay: float,
            events_subscribed: dict[str, Handler],
    ):
        self._delay = delay
        self._result_task_queue = Queue(maxsize=MAX_SIZE)
        self._task_queue = events_subscribed

    async def worker(self):
        """
        Обрабатывает результаты задач, подготовленных методом :py:meth:`Handler._update`.

        Метод получает завершенные задачи из очереди результатов и передает
        полученные данные соответствующему обработчику через функцию,
        сохраненную вместе с задачей.

        Вызов обработчика выполняется через `dispatch_func` (которая является :py:meth:`Handler.dispatch`),
        куда передается результат выполнения задачи (который лежит в `task.result()`)
        и глобальная очередь задач `task_queue_` (она же :py:meth:`EventLoop._task_queue`)


        Например, для :py:class:`ChatHandler` результатом задачи (который лежит в `task.result()`) может быть ответ
        API GGSel с информацией о чатах с непрочитанными сообщениями. Этот результат
        передается в обработчик, который выполняет дальнейшую обработку событий.
        """
        while True:
            task, dispatch_func, task_queue_ = await self._result_task_queue.get()

            try:
                dispatch_func(task.result(), task_queue_)
            finally:
                self._result_task_queue.task_done()

    def _done_callback(
            self,
            task: Task,
            dispatch_func: Callable,
    ):
        """
        Функция callback-адаптер, для вызова асинхронной функции :py:meth:`EventLoop._put_result`,
        котора сохранит результат работы

        :param task: Task, созданный в :py:meth:`Handler.update`
        :param dispatch_func: Функция :py:meth:`Handler.dispatch` у класса, наследующегося от :py:class:`Handler`
        """
        create_task(self._put_result(task, dispatch_func))

    async def _put_result(
            self,
            task: Task,
            dispatch_func: Callable,
    ):
        """
        Данный метод дожидается добавления выполненной задачи (переменная `task`) из метода :py:meth:`Handler.update`
        в :py:attr:`EventLoop._result_task_queue`.

        Этот метод сделан потому что :py:attr:`EventLoop._result_task_queue` может быть переполнено
        и требуется `await` для ожидание, когда он станет свободным

        :param task: Task, созданный в :py:meth:`Handler.update`
        :param dispatch_func: Функция :py:meth:`Handler.dispatch` у класса, наследующегося от :py:class:`Handler`
        """
        await self._result_task_queue.put(
            (task, dispatch_func, self._task_queue)
        )

    async def producer(self):
        while True:
            for handler_title, handler in list(self._task_queue.items()):
                handler: Handler

                self._task_queue.pop(handler_title)
                handler.update(self._done_callback)

            await sleep(self._delay)
