// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @title MultiPartyApproval
/// @notice Two-person integrity (2-of-3), controlled emergency path, shared 2-of-3 policy updates,
///         and tamper-evident event logging for privileged backup deletion requests.
contract MultiPartyApproval {
    enum RequestStatus {
        Pending,
        Approved,
        Denied,
        Expired,
        Stale,
        Executed
    }

    enum VoteType {
        Approve,
        Reject
    }

    struct Policy {
        uint32 version;
        address[3] primaries;
        address backup;
        uint64 tWait;
        uint64 tExpire;
        uint64 tExec;
    }

    struct Request {
        uint256 id;
        bytes32 actionHash;
        address requester;
        uint32 policyVersion;
        RequestStatus status;
        bool isEmergency;
        uint64 createdAt;
        uint64 approvedAt;
        uint64 executedAt;
        uint8 primaryApprovals;
        uint8 primaryRejections;
        bool backupApproved;
        bytes32 outcomeHash;
        uint64 tWait;
        uint64 tExpire;
        uint64 tExec;
    }

    struct PolicyProposal {
        uint256 id;
        address proposer;
        uint32 basePolicyVersion;
        address[3] newPrimaries;
        address newBackup;
        uint64 newTWait;
        uint64 newTExpire;
        uint64 newTExec;
        uint8 approvals;
        bool applied;
        bool stale;
        uint64 createdAt;
    }

    address public immutable executor;
    uint32 public currentPolicyVersion;
    uint256 public nextRequestId = 1;
    uint256 public nextProposalId = 1;

    mapping(uint32 => Policy) private policies;
    mapping(uint256 => Request) private requests;
    mapping(uint256 => mapping(address => bool)) public hasVotedRequest;
    mapping(uint256 => mapping(address => VoteType)) public requestVotes;

    mapping(uint256 => PolicyProposal) private proposals;
    mapping(uint256 => mapping(address => bool)) public hasVotedProposal;

    event PolicyInitialized(
        uint32 indexed version,
        address[3] primaries,
        address backup,
        address executor,
        uint64 tWait,
        uint64 tExpire,
        uint64 tExec,
        uint64 timestamp
    );

    event RequestCreated(
        uint256 indexed requestId,
        address indexed requester,
        bytes32 actionHash,
        uint32 policyVersion,
        uint64 tWait,
        uint64 tExpire,
        uint64 tExec,
        uint64 timestamp
    );

    event RequestVoted(
        uint256 indexed requestId,
        address indexed voter,
        uint8 vote,
        bool isBackup,
        uint8 primaryApprovals,
        uint8 primaryRejections,
        bool backupApproved,
        uint64 timestamp
    );

    event RequestApproved(
        uint256 indexed requestId,
        bool isEmergency,
        uint64 approvedAt
    );

    event RequestDenied(
        uint256 indexed requestId,
        uint64 timestamp
    );

    event RequestExpired(
        uint256 indexed requestId,
        address indexed caller,
        uint8 previousStatus,
        uint64 timestamp
    );

    event RequestMarkedStale(
        uint256 indexed requestId,
        address indexed caller,
        uint32 requestPolicyVersion,
        uint32 currentPolicyVersion,
        uint64 timestamp
    );

    event RequestExecuted(
        uint256 indexed requestId,
        address indexed executor,
        bytes32 actionHash,
        bytes32 outcomeHash,
        uint64 executedAt
    );

    event PolicyProposed(
        uint256 indexed proposalId,
        address indexed proposer,
        uint32 basePolicyVersion,
        address[3] newPrimaries,
        address newBackup,
        uint64 newTWait,
        uint64 newTExpire,
        uint64 newTExec,
        uint64 timestamp
    );

    event PolicyProposalVoted(
        uint256 indexed proposalId,
        address indexed voter,
        uint8 approvals,
        uint64 timestamp
    );

    event PolicyUpdated(
        uint32 indexed newVersion,
        uint256 indexed proposalId,
        address[3] primaries,
        address backup,
        uint64 tWait,
        uint64 tExpire,
        uint64 tExec,
        uint64 timestamp
    );

    constructor(
        address[3] memory initialPrimaries,
        address initialBackup,
        address executorAddress,
        uint64 tWait,
        uint64 tExpire,
        uint64 tExec
    ) {
        require(executorAddress != address(0), "ZERO_ADDRESS");
        executor = executorAddress;

        _validatePolicyParams(initialPrimaries, initialBackup, tWait, tExpire, tExec);

        currentPolicyVersion = 1;
        policies[1] = Policy({
            version: 1,
            primaries: initialPrimaries,
            backup: initialBackup,
            tWait: tWait,
            tExpire: tExpire,
            tExec: tExec
        });

        emit PolicyInitialized(
            1,
            initialPrimaries,
            initialBackup,
            executorAddress,
            tWait,
            tExpire,
            tExec,
            uint64(block.timestamp)
        );
    }

    function _validatePolicyParams(
        address[3] memory primaries,
        address backup,
        uint64 tWait,
        uint64 tExpire,
        uint64 tExec
    ) internal view {
        require(tWait > 0 && tExpire > tWait && tExec > 0, "INVALID_TIME_PARAMS");
        require(
            primaries[0] != address(0) &&
                primaries[1] != address(0) &&
                primaries[2] != address(0) &&
                backup != address(0),
            "ZERO_ADDRESS"
        );
        require(
            primaries[0] != executor &&
                primaries[1] != executor &&
                primaries[2] != executor &&
                backup != executor,
            "EXECUTOR_ROLE_CONFLICT"
        );
        require(
            primaries[0] != primaries[1] &&
                primaries[0] != primaries[2] &&
                primaries[1] != primaries[2] &&
                primaries[0] != backup &&
                primaries[1] != backup &&
                primaries[2] != backup,
            "DUPLICATE_APPROVER"
        );
    }

    function _isPrimaryInPolicy(Policy storage pol, address account) internal view returns (bool) {
        return
            pol.primaries[0] == account ||
            pol.primaries[1] == account ||
            pol.primaries[2] == account;
    }

    function createRequest(bytes32 actionHash) external returns (uint256 requestId) {
        require(actionHash != bytes32(0), "ACTION_HASH_ZERO");

        Policy storage pol = policies[currentPolicyVersion];
        requestId = nextRequestId++;
        uint64 nowTs = uint64(block.timestamp);

        requests[requestId] = Request({
            id: requestId,
            actionHash: actionHash,
            requester: msg.sender,
            policyVersion: pol.version,
            status: RequestStatus.Pending,
            isEmergency: false,
            createdAt: nowTs,
            approvedAt: 0,
            executedAt: 0,
            primaryApprovals: 0,
            primaryRejections: 0,
            backupApproved: false,
            outcomeHash: bytes32(0),
            tWait: pol.tWait,
            tExpire: pol.tExpire,
            tExec: pol.tExec
        });

        emit RequestCreated(
            requestId,
            msg.sender,
            actionHash,
            pol.version,
            pol.tWait,
            pol.tExpire,
            pol.tExec,
            nowTs
        );
    }

    function voteRequest(uint256 requestId, VoteType vote) external {
        Request storage req = requests[requestId];
        require(req.id != 0, "REQUEST_NOT_FOUND");
        require(req.status == RequestStatus.Pending, "REQUEST_NOT_PENDING");
        require(req.policyVersion == currentPolicyVersion, "REQUEST_STALE");

        uint64 nowTs = uint64(block.timestamp);
        require(nowTs < req.createdAt + req.tExpire, "REQUEST_EXPIRED");

        Policy storage pol = policies[req.policyVersion];
        bool isPrimary = _isPrimaryInPolicy(pol, msg.sender);
        bool isBackup = (pol.backup == msg.sender);
        require(isPrimary || isBackup, "NOT_AUTHORIZED");
        require(!hasVotedRequest[requestId][msg.sender], "ALREADY_VOTED");

        if (isBackup) {
            require(vote == VoteType.Approve, "BACKUP_REJECT_FORBIDDEN");
            require(nowTs >= req.createdAt + req.tWait, "BACKUP_BEFORE_TWAIT");
            req.backupApproved = true;
        } else {
            if (vote == VoteType.Approve) {
                req.primaryApprovals += 1;
            } else {
                req.primaryRejections += 1;
            }
        }

        hasVotedRequest[requestId][msg.sender] = true;
        requestVotes[requestId][msg.sender] = vote;

        emit RequestVoted(
            requestId,
            msg.sender,
            uint8(vote),
            isBackup,
            req.primaryApprovals,
            req.primaryRejections,
            req.backupApproved,
            nowTs
        );

        if (req.primaryApprovals == 2) {
            req.status = RequestStatus.Approved;
            req.isEmergency = false;
            req.approvedAt = nowTs;
            emit RequestApproved(requestId, false, nowTs);
        } else if (req.primaryRejections == 2) {
            req.status = RequestStatus.Denied;
            emit RequestDenied(requestId, nowTs);
        } else if (
            nowTs >= req.createdAt + req.tWait &&
            req.primaryRejections == 0 &&
            req.primaryApprovals == 1 &&
            req.backupApproved
        ) {
            req.status = RequestStatus.Approved;
            req.isEmergency = true;
            req.approvedAt = nowTs;
            emit RequestApproved(requestId, true, nowTs);
        }
    }

    function expireRequest(uint256 requestId) external {
        Request storage req = requests[requestId];
        require(req.id != 0, "REQUEST_NOT_FOUND");
        uint64 nowTs = uint64(block.timestamp);

        if (req.status == RequestStatus.Pending) {
            require(req.policyVersion == currentPolicyVersion, "REQUEST_STALE");
            require(nowTs > req.createdAt + req.tExpire, "NOT_EXPIRED");
        } else if (req.status == RequestStatus.Approved) {
            require(nowTs > req.approvedAt + req.tExec, "NOT_EXPIRED");
        } else {
            revert("REQUEST_NOT_EXPIRABLE");
        }

        uint8 prev = uint8(req.status);
        req.status = RequestStatus.Expired;
        emit RequestExpired(requestId, msg.sender, prev, nowTs);
    }

    function markStale(uint256 requestId) external {
        Request storage req = requests[requestId];
        require(req.id != 0, "REQUEST_NOT_FOUND");
        require(req.status == RequestStatus.Pending, "REQUEST_NOT_PENDING");
        require(req.policyVersion < currentPolicyVersion, "NOT_STALE");

        req.status = RequestStatus.Stale;
        emit RequestMarkedStale(
            requestId,
            msg.sender,
            req.policyVersion,
            currentPolicyVersion,
            uint64(block.timestamp)
        );
    }

    function verifyExecutable(uint256 requestId, bytes32 expectedActionHash) external view returns (bool) {
        Request storage req = requests[requestId];
        if (req.id == 0) {
            return false;
        }
        if (req.status != RequestStatus.Approved) {
            return false;
        }
        if (req.actionHash != expectedActionHash) {
            return false;
        }
        if (uint64(block.timestamp) > req.approvedAt + req.tExec) {
            return false;
        }
        return true;
    }

    function markExecuted(uint256 requestId, bytes32 outcomeHash) external {
        require(msg.sender == executor, "NOT_EXECUTOR");
        require(outcomeHash != bytes32(0), "OUTCOME_HASH_ZERO");

        Request storage req = requests[requestId];
        require(req.id != 0, "REQUEST_NOT_FOUND");
        if (req.status == RequestStatus.Executed) {
            revert("ALREADY_EXECUTED");
        }
        require(req.status == RequestStatus.Approved, "REQUEST_NOT_APPROVED");

        uint64 nowTs = uint64(block.timestamp);
        require(nowTs <= req.approvedAt + req.tExec, "EXEC_WINDOW_EXPIRED");

        req.status = RequestStatus.Executed;
        req.executedAt = nowTs;
        req.outcomeHash = outcomeHash;

        emit RequestExecuted(requestId, msg.sender, req.actionHash, outcomeHash, nowTs);
    }

    function proposePolicy(
        address[3] calldata newPrimaries,
        address newBackup,
        uint64 newTWait,
        uint64 newTExpire,
        uint64 newTExec
    ) external returns (uint256 proposalId) {
        Policy storage pol = policies[currentPolicyVersion];
        require(_isPrimaryInPolicy(pol, msg.sender), "NOT_AUTHORIZED");
        _validatePolicyParams(newPrimaries, newBackup, newTWait, newTExpire, newTExec);

        proposalId = nextProposalId++;
        uint64 nowTs = uint64(block.timestamp);

        proposals[proposalId] = PolicyProposal({
            id: proposalId,
            proposer: msg.sender,
            basePolicyVersion: currentPolicyVersion,
            newPrimaries: newPrimaries,
            newBackup: newBackup,
            newTWait: newTWait,
            newTExpire: newTExpire,
            newTExec: newTExec,
            approvals: 0,
            applied: false,
            stale: false,
            createdAt: nowTs
        });

        emit PolicyProposed(
            proposalId,
            msg.sender,
            currentPolicyVersion,
            newPrimaries,
            newBackup,
            newTWait,
            newTExpire,
            newTExec,
            nowTs
        );
    }

    function votePolicy(uint256 proposalId) external {
        PolicyProposal storage prop = proposals[proposalId];
        require(prop.id != 0, "PROPOSAL_NOT_FOUND");
        require(!prop.applied, "PROPOSAL_ALREADY_APPLIED");
        require(!prop.stale && prop.basePolicyVersion == currentPolicyVersion, "PROPOSAL_STALE");

        Policy storage pol = policies[currentPolicyVersion];
        require(_isPrimaryInPolicy(pol, msg.sender), "NOT_AUTHORIZED");
        require(!hasVotedProposal[proposalId][msg.sender], "ALREADY_VOTED");

        uint64 nowTs = uint64(block.timestamp);
        hasVotedProposal[proposalId][msg.sender] = true;
        prop.approvals += 1;

        emit PolicyProposalVoted(proposalId, msg.sender, prop.approvals, nowTs);

        if (prop.approvals == 2) {
            prop.applied = true;
            uint32 newVersion = currentPolicyVersion + 1;
            currentPolicyVersion = newVersion;

            policies[newVersion] = Policy({
                version: newVersion,
                primaries: prop.newPrimaries,
                backup: prop.newBackup,
                tWait: prop.newTWait,
                tExpire: prop.newTExpire,
                tExec: prop.newTExec
            });

            emit PolicyUpdated(
                newVersion,
                proposalId,
                prop.newPrimaries,
                prop.newBackup,
                prop.newTWait,
                prop.newTExpire,
                prop.newTExec,
                nowTs
            );
        }
    }

    function getPolicy() external view returns (Policy memory) {
        return policies[currentPolicyVersion];
    }

    function getPolicyByVersion(uint32 version) external view returns (Policy memory) {
        Policy memory pol = policies[version];
        require(pol.version != 0, "POLICY_NOT_FOUND");
        return pol;
    }

    function getRequest(uint256 requestId) external view returns (Request memory) {
        Request memory req = requests[requestId];
        require(req.id != 0, "REQUEST_NOT_FOUND");
        return req;
    }

    function getPolicyProposal(uint256 proposalId) external view returns (PolicyProposal memory) {
        PolicyProposal memory prop = proposals[proposalId];
        require(prop.id != 0, "PROPOSAL_NOT_FOUND");
        if (!prop.applied && prop.basePolicyVersion < currentPolicyVersion) {
            prop.stale = true;
        }
        return prop;
    }
}
