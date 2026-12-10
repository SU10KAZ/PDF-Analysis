"""The precedents' vectors (`EMBED-01`, `ADR-0029` decision 8, `FORK-L3`): the queue, the encoder and the pause.

This is the one part of the ``precedents`` context that touches a store. The core beside it (``labels``, ``votes``, ``advice`` ...) stays a pure,
model-free reading; what is here moves the *encoder's* work:

* :mod:`~auditmanager.precedents.vectors.intents` -- the text an encoder reads for a case, and the check of a vector's bytes;
* :mod:`~auditmanager.precedents.vectors.embedder` -- the client of the resident ``bge-embed`` (identity, token limit, batches);
* :mod:`~auditmanager.precedents.vectors.encode_pass` -- the worker's pass that encodes the queue as it fills;
* :mod:`~auditmanager.precedents.vectors.repository` -- the SQL of the queue, the vectors and the control row;
* :mod:`~auditmanager.precedents.vectors.control` -- the pause of the vectors and its read, behind the two routes of the surface;
* :mod:`~auditmanager.precedents.vectors.query_vectors` -- the flow's critic observations, encoded before their examples are prepared.

The night window that held the stand's runs while a container encoded is removed (`FORK-L3` A2, contract 1.63.0).

Other contexts import ``auditmanager.precedents.public`` and nothing deeper.
"""
