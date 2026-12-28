// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

contract MultiPartyApproval {
    enum RequestStatus {
        Pending,
        Approved,
        Denied,
        Expired,
        Executed
    }

    enum VoteType {
        Approve,
        Reject
    }

    struct Policy {
        uint32 version;
        address[3] primaries;
        uint64 tExpire;
        uint64 tExec;
    }

    struct Request {
        uint256 id;
        bytes32 actionHash;
        address requester;
        uint32 policyVersion;
        RequestStatus status;
        uint64 createdAt;
        uint64 approvedAt;
        uint64 executedAt;
        uint8 primaryApprovals;
        uint8 primaryRejections;
        bytes32 outcomeHash;
    }

    address public immutable executor;
    uint32 public currentPolicyVersion;
    uint256 public nextRequestId = 1;

    mapping(uint32 => Policy) private policies;
    mapping(uint256 => Request) private requests;
    mapping(uint256 => mapping(address => bool)) public hasVotedRequest;
    mapping(uint256 => mapping(address => VoteType)) public requestVotes;

    event PolicyInitialized(
        uint32 indexed version,
        address[3] primaries,
        address executor,
        uint64 tExpire,
        uint64 tExec,
        uint64 timestamp
    );

    event RequestCreated(
        uint256 indexed requestId,
        address indexed requester,
        bytes32 actionHash,
        uint32 policyVersion,
        uint64 timestamp
    );

    event RequestVoted(
        uint256 indexed requestId,
        address indexed voter,
        uint8 vote,
        uint8 primaryApprovals,
        uint8 primaryRejections,
        uint64 timestamp
    );

    event RequestApproved(uint256 indexed requestId, uint64 approvedAt);
    event RequestDenied(uint256 indexed requestId, uint64 timestamp);
    event RequestExecuted(
        uint256 indexed requestId,
        address indexed executor,
        bytes32 actionHash,
        bytes32 outcomeHash,
        uint64 executedAt
    );

    constructor(
        address[3] memory initialPrimaries,
        address executorAddress,
        uint64 tExpire,
        uint64 tExec
    ) {
        require(executorAddress != address(0), "ZERO_ADDRESS");
        require(tExpire > 0 && tExec > 0, "INVALID_TIME_PARAMS");
        require(
            initialPrimaries[0] != address(0) &&
                initialPrimaries[1] != address(0) &&
                initialPrimaries[2] != address(0),
            "ZERO_ADDRESS"
        );
        require(
            initialPrimaries[0] != initialPrimaries[1] &&
                initialPrimaries[0] != initialPrimaries[2] &&
                initialPrimaries[1] != initialPrimaries[2],
            "DUPLICATE_APPROVER"
        );

        executor = executorAddress;
        currentPolicyVersion = 1;
        policies[1] = Policy({
            version: 1,
            primaries: initialPrimaries,
            tExpire: tExpire,
            tExec: tExec
        });

        emit PolicyInitialized(
            1,
            initialPrimaries,
            executorAddress,
            tExpire,
            tExec,
            uint64(block.timestamp)
        );
    }

    function _isPrimary(Policy storage pol, address account) internal view returns (bool) {
        return
            pol.primaries[0] == account ||
            pol.primaries[1] == account ||
            pol.primaries[2] == account;
    }

    function createRequest(bytes32 actionHash) external returns (uint256 requestId) {
        require(actionHash != bytes32(0), "ACTION_HASH_ZERO");

        requestId = nextRequestId++;
        uint64 nowTs = uint64(block.timestamp);

        requests[requestId] = Request({
            id: requestId,
            actionHash: actionHash,
            requester: msg.sender,
            policyVersion: currentPolicyVersion,
            status: RequestStatus.Pending,
            createdAt: nowTs,
            approvedAt: 0,
            executedAt: 0,
            primaryApprovals: 0,
            primaryRejections: 0,
            outcomeHash: bytes32(0)
        });

        emit RequestCreated(requestId, msg.sender, actionHash, currentPolicyVersion, nowTs);
    }

    function voteRequest(uint256 requestId, VoteType vote) external {
        Request storage req = requests[requestId];
        require(req.id != 0, "REQUEST_NOT_FOUND");
        require(req.status == RequestStatus.Pending, "REQUEST_NOT_PENDING");

        Policy storage pol = policies[req.policyVersion];
        uint64 nowTs = uint64(block.timestamp);
        require(nowTs <= req.createdAt + pol.tExpire, "REQUEST_EXPIRED");
        require(_isPrimary(pol, msg.sender), "NOT_AUTHORIZED");
        require(!hasVotedRequest[requestId][msg.sender], "ALREADY_VOTED");

        if (vote == VoteType.Approve) {
            req.primaryApprovals += 1;
        } else {
            req.primaryRejections += 1;
        }

        hasVotedRequest[requestId][msg.sender] = true;
        requestVotes[requestId][msg.sender] = vote;

        emit RequestVoted(
            requestId,
            msg.sender,
            uint8(vote),
            req.primaryApprovals,
            req.primaryRejections,
            nowTs
        );

        if (req.primaryApprovals == 2) {
            req.status = RequestStatus.Approved;
            req.approvedAt = nowTs;
            emit RequestApproved(requestId, nowTs);
        } else if (req.primaryRejections == 2) {
            req.status = RequestStatus.Denied;
            emit RequestDenied(requestId, nowTs);
        }
    }

    function verifyExecutable(uint256 requestId, bytes32 expectedActionHash) external view returns (bool) {
        Request storage req = requests[requestId];
        if (req.id == 0 || req.status != RequestStatus.Approved) {
            return false;
        }
        if (req.actionHash != expectedActionHash) {
            return false;
        }
        Policy storage pol = policies[req.policyVersion];
        return uint64(block.timestamp) <= req.approvedAt + pol.tExec;
    }

    function markExecuted(uint256 requestId, bytes32 outcomeHash) external {
        require(msg.sender == executor, "NOT_EXECUTOR");
        require(outcomeHash != bytes32(0), "OUTCOME_HASH_ZERO");

        Request storage req = requests[requestId];
        require(req.id != 0, "REQUEST_NOT_FOUND");
        require(req.status == RequestStatus.Approved, "REQUEST_NOT_APPROVED");

        Policy storage pol = policies[req.policyVersion];
        uint64 nowTs = uint64(block.timestamp);
        require(nowTs <= req.approvedAt + pol.tExec, "EXEC_WINDOW_EXPIRED");

        req.status = RequestStatus.Executed;
        req.executedAt = nowTs;
        req.outcomeHash = outcomeHash;

        emit RequestExecuted(requestId, msg.sender, req.actionHash, outcomeHash, nowTs);
    }

    function getPolicy() external view returns (Policy memory) {
        return policies[currentPolicyVersion];
    }

    function getRequest(uint256 requestId) external view returns (Request memory) {
        Request memory req = requests[requestId];
        require(req.id != 0, "REQUEST_NOT_FOUND");
        return req;
    }
}
